"""
minutes/ollama_client.py

Talks to Ollama, the local LLM server, over its HTTP API on this PC
(http://localhost:11434). Ollama for Windows is an ordinary installed
program — no Docker. Based on LR-system's app/llm/client.py (asynchronous
httpx there); synchronous here, with the standard library only, because
the desktop app runs it on a background thread.
"""

import json
import urllib.error
import urllib.request

DEFAULT_URL = "http://localhost:11434"


class OllamaError(RuntimeError):
    pass


class OllamaClient:
    def __init__(self, base_url=DEFAULT_URL):
        self.base_url = base_url.rstrip("/")

    def _post(self, path, payload, timeout):
        request = urllib.request.Request(
            self.base_url + path, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300]
            raise OllamaError(f"HTTP {e.code}: {detail}") from e
        except (urllib.error.URLError, OSError) as e:
            raise OllamaError(str(e)) from e

    def is_ready(self):
        """Whether Ollama is running."""
        try:
            with urllib.request.urlopen(self.base_url + "/api/tags", timeout=5) as response:
                return response.status == 200
        except (urllib.error.URLError, OSError):
            return False

    def has_model(self, model):
        """Whether `model` (e.g. "qwen3.5:9b") has been downloaded."""
        try:
            with urllib.request.urlopen(self.base_url + "/api/tags", timeout=5) as response:
                names = [m.get("name", "") for m in json.loads(response.read().decode("utf-8")).get("models", [])]
        except (urllib.error.URLError, OSError, ValueError):
            return False
        wanted = model if ":" in model else model + ":latest"
        return wanted in names or model in names

    def chat(self, model, prompt, max_tokens=4096, temperature=0.2, num_ctx=32768, num_gpu=None,
             json_schema=None, timeout=600.0):
        """The model's answer to `prompt` (Ollama /api/generate)."""
        payload = {
            "model": model,
            "prompt": prompt,
            "stream": False,
            # Thinking models (qwen3 and later) answer with the JSON only,
            # so the token limit isn't spent on thoughts (LR-system).
            "think": False,
            # num_ctx set explicitly: Ollama's small default made long
            # prompts leave no room for the answer (LR-system, 3-hour test).
            "options": {"num_predict": max_tokens, "temperature": temperature, "num_ctx": num_ctx},
        }
        if json_schema is not None:
            payload["format"] = json_schema   # answer constrained to this JSON schema
        if num_gpu is not None:
            payload["options"]["num_gpu"] = num_gpu   # all layers on the GPU (about 3x faster)
        try:
            return self._post("/api/generate", payload, timeout).get("response", "")
        except OllamaError:
            if num_gpu is None:
                raise
            # Not enough graphics memory for every layer: let Ollama place them.
            payload["options"].pop("num_gpu")
            return self._post("/api/generate", payload, timeout).get("response", "")

    def unload_model(self, model):
        """Frees the graphics memory the model holds."""
        self._post("/api/generate", {"model": model, "keep_alive": 0}, 30)
