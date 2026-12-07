"""Provider-agnostic JSON LLM client (Gemini / Groq / OpenAI)."""
import json
import re
from typing import Protocol

import requests

from app.config import settings

DEFAULT_MODELS = {"gemini": "gemini-2.0-flash", "groq": "llama-3.3-70b-versatile", "openai": "gpt-4o-mini"}


class LLM(Protocol):
    def complete_json(self, system: str, user: str) -> dict: ...
    def complete_text(self, system: str, user: str) -> str: ...


def extract_json(raw: str) -> dict:
    """Parse JSON even if the model wrapped it in markdown fences or added chatter."""
    raw = raw.strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.I)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", raw, re.S)
        if not m:
            raise
        return json.loads(m.group(0))


class HTTPLLM:
    def __init__(self, provider: str | None = None, model: str | None = None):
        self.provider = (provider or settings.llm_provider).lower()
        if self.provider not in DEFAULT_MODELS:
            raise ValueError(f"Unsupported LLM_PROVIDER '{self.provider}'")
        self.model = model or settings.llm_model or DEFAULT_MODELS[self.provider]

    # -- public API -----------------------------------------------------
    def complete_json(self, system: str, user: str) -> dict:
        return extract_json(self._call(system, user, json_mode=True))

    def complete_text(self, system: str, user: str) -> str:
        return self._call(system, user, json_mode=False).strip()

    # -- providers ------------------------------------------------------
    def _call(self, system: str, user: str, json_mode: bool) -> str:
        if self.provider == "gemini":
            return self._gemini(system, user, json_mode)
        return self._openai_compatible(system, user, json_mode)

    def _gemini(self, system, user, json_mode):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"temperature": 0},
        }
        if json_mode:
            body["generationConfig"]["responseMimeType"] = "application/json"
        r = requests.post(url, params={"key": settings.gemini_api_key}, json=body, timeout=60)
        r.raise_for_status()
        return r.json()["candidates"][0]["content"]["parts"][0]["text"]

    def _openai_compatible(self, system, user, json_mode):
        if self.provider == "groq":
            url, key = "https://api.groq.com/openai/v1/chat/completions", settings.groq_api_key
        else:
            url, key = "https://api.openai.com/v1/chat/completions", settings.openai_api_key
        body = {
            "model": self.model,
            "temperature": 0,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        r = requests.post(url, headers={"Authorization": f"Bearer {key}"}, json=body, timeout=60)
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]
