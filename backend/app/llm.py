"""Single HTTPS adapter for Gemini or Groq with strict short timeouts."""

import httpx

from app.config import Settings

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


def _resolve_provider_and_key(settings: Settings) -> tuple[str | None, str | None, str]:
    provider = (settings.llm_provider or "").lower()
    if provider == "gemini":
        key = settings.gemini_api_key or settings.llm_api_key
        model = settings.llm_model or "gemini-2.0-flash"
        return ("gemini", key, model) if key else (None, None, model)
    if provider == "groq":
        key = settings.llm_api_key
        model = settings.llm_model or "llama-3.1-8b-instant"
        return ("groq", key, model) if key else (None, None, model)
    # Fallback: use whichever key exists.
    if settings.gemini_api_key:
        return ("gemini", settings.gemini_api_key, settings.llm_model or "gemini-2.0-flash")
    if settings.llm_api_key:
        return ("groq", settings.llm_api_key, settings.llm_model or "llama-3.1-8b-instant")
    return (None, None, "")


async def generate_text(
    prompt: str,
    settings: Settings,
    *,
    system: str = "",
    timeout: float = 3.5,
    max_tokens: int = 80,
) -> str | None:
    """Call Groq or Gemini HTTPS API. Returns None on missing key, timeout, or error."""
    provider, key, model = _resolve_provider_and_key(settings)
    if not provider or not key:
        return None

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            if provider == "groq":
                messages = []
                if system:
                    messages.append({"role": "system", "content": system})
                messages.append({"role": "user", "content": prompt})
                resp = await client.post(
                    GROQ_URL,
                    headers={
                        "Authorization": f"Bearer {key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": model,
                        "messages": messages,
                        "temperature": 0.2,
                        "max_tokens": max_tokens,
                    },
                )
                if resp.status_code != 200:
                    return None
                data = resp.json()
                return data["choices"][0]["message"]["content"].strip()

            # Gemini REST API
            body = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {
                    "temperature": 0.2,
                    "maxOutputTokens": max_tokens,
                },
            }
            if system:
                body["systemInstruction"] = {"parts": [{"text": system}]}
            resp = await client.post(
                GEMINI_URL.format(model=model),
                params={"key": key},
                json=body,
            )
            if resp.status_code != 200:
                return None
            data = resp.json()
            return data["candidates"][0]["content"]["parts"][0]["text"].strip()
    except (httpx.HTTPError, KeyError, IndexError, ValueError):
        return None
