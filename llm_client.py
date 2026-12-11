import json
import logging
import os
import re
from typing import Type, TypeVar

from pydantic import BaseModel

logger = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


def _extract_json_text(raw: str) -> str:
    """Strip markdown code fences if the LLM wrapped its JSON output."""
    text = raw.strip()
    match = re.search(r"```(?:json)?\s*(.*?)\s*```", text, re.DOTALL)
    if match:
        return match.group(1).strip()
    return text


class CloudLLMClient:
    """Unified free-tier Cloud AI client (Gemini primary + Groq fallback)."""

    def __init__(
        self,
        provider: str | None = None,
        gemini_model: str = "gemini-2.5-flash",
        groq_model: str = "llama-3.3-70b-versatile",
    ):
        self.provider = (provider or os.getenv("LLM_PROVIDER", "gemini")).lower()
        self.gemini_model = gemini_model
        self.groq_model = groq_model

    def generate_text(self, prompt: str, system_prompt: str = "") -> str:
        """Call the configured cloud LLM, falling back to the secondary free provider."""
        order = ["gemini", "groq"] if self.provider == "gemini" else ["groq", "gemini"]
        last_error: Exception | None = None

        for name in order:
            try:
                if name == "gemini" and os.getenv("GEMINI_API_KEY"):
                    return self._call_gemini(prompt, system_prompt)
                if name == "groq" and os.getenv("GROQ_API_KEY"):
                    return self._call_groq(prompt, system_prompt)
            except Exception as exc:
                logger.warning("LLM provider '%s' failed: %s", name, exc)
                last_error = exc

        if last_error:
            raise RuntimeError(f"All configured LLM providers failed: {last_error}") from last_error
        raise RuntimeError(
            "No LLM API key configured. Set GEMINI_API_KEY or GROQ_API_KEY in secrets/.env."
        )

    def generate_json(
        self, prompt: str, schema_cls: Type[T], system_prompt: str = ""
    ) -> T:
        """Generate structured JSON and validate it against a Pydantic model."""
        schema_hint = json.dumps(schema_cls.model_json_schema(), indent=2)
        full_prompt = (
            f"{prompt}\n\n"
            f"Respond ONLY with valid JSON matching this schema (no extra text):\n"
            f"{schema_hint}"
        )
        raw = self.generate_text(full_prompt, system_prompt=system_prompt)
        cleaned = _extract_json_text(raw)
        return schema_cls.model_validate_json(cleaned)

    def _call_gemini(self, prompt: str, system_prompt: str) -> str:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
        config = (
            types.GenerateContentConfig(system_instruction=system_prompt)
            if system_prompt
            else None
        )
        response = client.models.generate_content(
            model=self.gemini_model,
            contents=prompt,
            config=config,
        )
        return response.text or ""

    def _call_groq(self, prompt: str, system_prompt: str) -> str:
        from openai import OpenAI

        client = OpenAI(
            api_key=os.getenv("GROQ_API_KEY"),
            base_url="https://api.groq.com/openai/v1",
        )
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        response = client.chat.completions.create(
            model=self.groq_model,
            messages=messages,
            temperature=0.2,
        )
        return response.choices[0].message.content or ""
