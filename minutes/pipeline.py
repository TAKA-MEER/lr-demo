"""
minutes/pipeline.py

Minutes from a labelled transcript, in two LLM stages — LR-system's
app/llm/pipeline.py (TAKA-MEER/lr-system at 7952d1c, used with its
author's permission), made synchronous for the desktop app; the prompts,
JSON schemas, topic merging and fallback are unchanged.

  Stage 1: the transcript in chunks of ~6000 characters; from each, the
           points discussed and actions agreed, as JSON.
  Merge:   the same topic from different chunks put together by program.
  Stage 2: everything into the final minutes JSON (constrained by a JSON
           schema; one retry; if that fails too, Stage 1's results merged
           by topic are used).
"""

import json
import logging
import re
import time

from .chunker import split_transcript
from .merge import merge_summaries
from .prompts import build_stage1_prompt, build_stage2_prompt

logger = logging.getLogger(__name__)

# LR-system's settings.yaml (llm:), tuned in its evaluations.
DEFAULT_CONFIG = {
    "model": "qwen3.5:9b",
    "max_tokens": 8192,
    "stage2_max_tokens": 8192,
    "structured_output": True,
    "num_gpu": 99,
    "chunk_chars": 6000,
    "prog_merge": True,
    "temperature": 0.2,
    "num_ctx": 32768,
}

STATUSES = ["合意済み", "継続協議", "保留"]
_DISCUSSION = {
    "type": "object",
    "properties": {
        "topic": {"type": "string"},
        "client_request": {"type": "string"},
        "our_response": {"type": "string"},
        "status": {"type": "string", "enum": STATUSES},
    },
    "required": ["topic", "client_request", "our_response", "status"],
}
_ACTION = {
    "type": "object",
    "properties": {
        "content": {"type": "string"},
        "owner": {"type": "string", "enum": ["our_side", "client"]},
        "deadline": {"type": "string"},
    },
    "required": ["content", "owner", "deadline"],
}
STAGE1_SCHEMA = {
    "type": "object",
    "properties": {"discussions": {"type": "array", "items": _DISCUSSION},
                   "action_items": {"type": "array", "items": _ACTION}},
    "required": ["discussions", "action_items"],
}
STAGE2_SCHEMA = {
    "type": "object",
    "properties": {
        "trial_name": {"type": "string"},
        "date": {"type": "string"},
        "location": {"type": "string"},
        "attendees": {"type": "object",
                      "properties": {"client": {"type": "array", "items": {"type": "string"}},
                                     "our_side": {"type": "array", "items": {"type": "string"}}},
                      "required": ["client", "our_side"]},
        "discussions": {"type": "array", "items": _DISCUSSION},
        "action_items": {"type": "array", "items": _ACTION},
    },
    "required": ["trial_name", "date", "location", "attendees", "discussions", "action_items"],
}


def extract_json(raw):
    # A ```json ... ``` fence, or explanation around it: take the JSON.
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", raw)
    if m:
        return m.group(1).strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start != -1 and end != -1 and end > start:
        return raw[start: end + 1]
    return raw.strip()


def _try_parse(raw):
    try:
        d = json.loads(extract_json(raw))
        return d if isinstance(d, dict) else None
    except json.JSONDecodeError:
        return None


def fallback_minutes(meta, raw, summaries=None):
    """Minutes without Stage 2: Stage 1's results merged by topic (a
    later status replaces an earlier one)."""
    discussions, actions = {}, []
    for s in summaries or []:
        for d in s.get("discussions", []) or []:
            if isinstance(d, dict) and d.get("topic"):
                key = re.sub(r"\s", "", d["topic"])
                prev = discussions.get(key, {})
                discussions[key] = {k: (d.get(k) or prev.get(k) or "")
                                    for k in ("topic", "client_request", "our_response", "status")}
        for a in s.get("action_items", []) or []:
            if isinstance(a, dict) and a.get("content") and all(a["content"] != x["content"] for x in actions):
                actions.append(a)
    return {
        "trial_name": meta.get("trial_name", ""),
        "date": meta.get("date", ""),
        "location": meta.get("location", ""),
        "attendees": meta.get("attendees", {"client": [], "our_side": []}),
        "discussions": list(discussions.values()),
        "action_items": actions,
        "raw": raw,
    }


# Added for voice_excel_filler: when the measured values go into the
# minutes as their own table (from the Excel sheet), readings with no
# exchange with the client are left out of 協議事項 — in the first trial,
# every value read aloud became a "topic" (極性試験, 耐電圧試験 … 合意済み).
RESULTS_TABLE_RULE = """
重要: 測定値・判定は、議事録に「試験結果」の表として別に記載される。
自社が測定値や判定を読み上げただけで、相手方の質問・要望・指摘・確認などのやり取りがない項目は
discussions に含めないこと。相手方とのやり取りがあった項目だけを discussions にする
(その場合は、やり取りに出てきた測定値・規格値は省略せずに書くこと)。
"""


def _with_rule(prompt, rule, before):
    """`rule` put into `prompt` just before the line starting with `before`."""
    at = prompt.rfind("\n" + before)
    return prompt if at == -1 else prompt[:at] + "\n" + rule.strip() + "\n" + prompt[at:]


def build_minutes(full_text, meta, llm_cfg, ollama, progress=None, results_table=False):
    """(minutes JSON, processing info). `full_text` is the transcript, one
    line per utterance as "[our_side] …" / "[client] …". progress(stage,
    done, total) is called as the work goes on. results_table: the measured
    values are listed separately (RESULTS_TABLE_RULE)."""
    cfg = dict(DEFAULT_CONFIG, **(llm_cfg or {}))
    model = cfg["model"]
    progress = progress or (lambda *args: None)
    info = {"stage1_chunks": 0, "stage1_seconds": 0.0, "stage2_seconds": 0.0, "stage2_parse_ok": True,
            "stage1_parse_fail": 0, "stage2_retries": 0}

    def call(prompt, schema, tokens):
        return ollama.chat(model=model, prompt=prompt, max_tokens=tokens, temperature=cfg["temperature"],
                           num_ctx=cfg["num_ctx"], num_gpu=cfg.get("num_gpu"),
                           json_schema=schema if cfg["structured_output"] else None)

    chunks = split_transcript(full_text, max_chars=cfg["chunk_chars"])
    info["stage1_chunks"] = len(chunks)
    summaries_raw, summaries = [], []
    t0 = time.time()
    for i, chunk in enumerate(chunks):
        progress("stage1", i, len(chunks))
        prompt = build_stage1_prompt(chunk)
        if results_table:
            prompt = _with_rule(prompt, RESULTS_TABLE_RULE, "会話:")
        raw = call(prompt, STAGE1_SCHEMA, cfg["max_tokens"])
        parsed = _try_parse(raw)
        if parsed is None:
            info["stage1_parse_fail"] += 1
            logger.warning("Stage1 [%d] JSON could not be read: %r", i + 1, raw[:500])
        summaries_raw.append(json.dumps(parsed, ensure_ascii=False) if parsed else raw)
        if parsed:
            summaries.append(parsed)
    info["stage1_seconds"] = round(time.time() - t0, 1)

    stage2_inputs = summaries_raw
    if cfg.get("prog_merge") and summaries:
        merged = merge_summaries(summaries)
        info["stage1_topics_total"] = sum(len(s.get("discussions") or []) for s in summaries)
        info["merged_topics"] = len(merged["discussions"])
        stage2_inputs = [json.dumps(merged, ensure_ascii=False)]

    progress("stage2", 0, 1)
    stage2_prompt = build_stage2_prompt(stage2_inputs, meta)
    if results_table:
        stage2_prompt = _with_rule(stage2_prompt, RESULTS_TABLE_RULE, "メタ情報:")
    info["stage2_prompt_chars"] = len(stage2_prompt)
    t0 = time.time()
    minutes_json, raw = None, ""
    for _attempt in range(2):
        raw = call(stage2_prompt, STAGE2_SCHEMA, cfg["stage2_max_tokens"])
        minutes_json = _try_parse(raw)
        if minutes_json is not None:
            break
        info["stage2_retries"] += 1
    info["stage2_seconds"] = round(time.time() - t0, 1)
    if minutes_json is None:
        info["stage2_parse_ok"] = False
        minutes_json = fallback_minutes(meta, raw, summaries)
    return minutes_json, info
