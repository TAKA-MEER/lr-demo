"""
minutes — witness-test minutes (議事録) from a session's labelled
transcript, with a local LLM (Ollama). Ported from the LR-system project
(TAKA-MEER/lr-system) with its author's permission; see pipeline.py.
"""

from .ollama_client import DEFAULT_URL, OllamaClient, OllamaError
from .pipeline import DEFAULT_CONFIG, build_minutes


def transcript_text(records):
    """The transcript as the LLM expects it: one line per utterance,
    "[our_side] …" or "[client] …", in the order spoken. A session
    without the earphone has no speakers; its entries are all given as
    our side's (the minutes then can't tell who asked and who answered)."""
    lines = []
    for record in records:
        segments = record.get("segments")
        if segments:
            for seg in segments:
                text = (seg.get("text") or "").strip()
                if text:
                    lines.append(f"[{seg.get('speaker') or 'client'}] {text}")
        else:
            for speaker, key in (("our_side", "text"), ("client", "client")):
                text = (record.get(key) or "").strip()
                if text:
                    lines.append(f"[{speaker}] {text}")
    return "\n".join(lines)


def has_speakers(records):
    return any(r.get("segments") for r in records)
