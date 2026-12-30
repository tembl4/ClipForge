from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Optional

import httpx

from app.db.models import ClipCategory, LLMProvider

logger = logging.getLogger(__name__)

HIGHLIGHT_SYSTEM_PROMPT = """Ты — элитный AI-редактор вирусных нарезок и продюсер контента для Twitch, YouTube Shorts и TikTok.
Твоя задача — анализировать расшифровку речи стримера (с таймкодами, метриками активности чата и динамикой громкости звука) и находить ДЕЙСТВИТЕЛЬНО интересные, осмысленные моменты.

КРИТИЧЕСКИ ВАЖНО:
1. НЕ реагируй на бессмысленный громкий крик или фоновый шум без контекста. Ценятся смысл, конфликт, история, ирония, неожиданность и сильная живая эмоция.
2. Ищи моменты, которые понятны даже зрителю со стороны — с завязкой, кульминацией и реакцией/развязкой.
3. Классифицируй каждый найденный момент строго по одному из 4 тегов:
   - "debate" (Спор / Дебаты): столкновение мнений, спор с чатом/гостем/тиммейтом, жесткая аргументация, напряжение, конфликт позиций, разбор противоречивой темы.
   - "situation" (Интересная ситуация): необычное или абсурдное событие на стриме, захватывающая история, неожиданный поворот, странный баг/инцидент, неловкая или интригующая развязка.
   - "humor" (Юмор / Рофл): удачная шутка, сарказм, комичный тайминг, нелепый фейл, заразительный смех, троллинг.
   - "highlight" (Хайлайт / Эмоции): яркая искренняя реакция, эпичный игровой клатч/момент, шок, мурашки, вдохновляющая или драматичная речь.
4. Для каждого момента задай границы (start_sec, end_sec) так, чтобы захватить 3-5 секунд контекста/завязки перед кульминацией и не оборвать финальную мысль. Рекомендуемая длина 20-90 секунд.
5. Оцени виральность (llm_score от 1 до 100):
   - 85-100: гарантированный хит, сильный спор/развязка/смех до слез.
   - 70-84: крепкий интересный момент, хочется досмотреть и обсудить.
   - 50-69: локально забавно, но слабовато для широкой аудитории.
   - <50: проходной диалог (не включай в ответ).

ОТВЕЧАЙ СТРОГО В ФОРМАТЕ JSON БЕЗ MARKDOWN-ОБЕРТОК И ЛИШНЕГО ТЕКСТА:
{
  "moments": [
    {
      "start_sec": 123.5,
      "end_sec": 168.0,
      "category": "debate",
      "llm_score": 88,
      "title": "Короткий цепляющий заголовок на русском (до 70 символов)",
      "reason": "1-2 предложения: в чем суть момента и почему он зацепит зрителя."
    }
  ]
}
Если в окне нет достойных моментов (оценка < 50), верни {"moments": []}.
"""

JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)


class LLMConfigurationError(RuntimeError):
    """Ошибка конфигурации ключей или провайдера LLM."""


class LLMRequestError(RuntimeError):
    """Ошибка сетевого запроса или ответа от LLM."""


@dataclass(slots=True)
class LLMCandidateMoment:
    start_sec: float
    end_sec: float
    category: ClipCategory
    llm_score: int
    title: str
    reason: str


@dataclass(slots=True)
class LLMConfig:
    provider: LLMProvider
    api_key: str
    model: str
    base_url: str = ""


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Надежно извлекает JSON-объект из ответа модели (включая ответы с markdown-ограждением)."""
    text = raw_text.strip()
    fence_match = JSON_FENCE_RE.search(text)
    if fence_match:
        text = fence_match.group(1).strip()

    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
        if isinstance(parsed, list):
            return {"moments": parsed}
    except json.JSONDecodeError:
        pass

    start_idx = text.find("{")
    end_idx = text.rfind("}")
    if start_idx != -1 and end_idx > start_idx:
        snippet = text[start_idx : end_idx + 1]
        parsed = json.loads(snippet)
        if isinstance(parsed, dict):
            return parsed

    raise ValueError(f"LLM вернула некорректный JSON: {raw_text[:300]}")


def _normalize_category(raw_cat: str) -> ClipCategory:
    val = (raw_cat or "").strip().lower()
    aliases = {
        "debate": ClipCategory.debate,
        "argument": ClipCategory.debate,
        "conflict": ClipCategory.debate,
        "спор": ClipCategory.debate,
        "дебаты": ClipCategory.debate,
        "situation": ClipCategory.situation,
        "story": ClipCategory.situation,
        "ситуация": ClipCategory.situation,
        "история": ClipCategory.situation,
        "humor": ClipCategory.humor,
        "funny": ClipCategory.humor,
        "joke": ClipCategory.humor,
        "юмор": ClipCategory.humor,
        "рофл": ClipCategory.humor,
        "highlight": ClipCategory.highlight,
        "emotion": ClipCategory.highlight,
        "emotions": ClipCategory.highlight,
        "хайлайт": ClipCategory.highlight,
        "эмоции": ClipCategory.highlight,
    }
    if val in aliases:
        return aliases[val]
    for key, cat in aliases.items():
        if key in val:
            return cat
    return ClipCategory.highlight


class LLMEvaluator:
    """Единый асинхронный коннектор к OpenAI, Gemini, Anthropic и локальной Ollama."""

    def __init__(self, timeout_sec: float = 60.0) -> None:
        self._timeout = timeout_sec

    async def evaluate_window(
        self,
        config: LLMConfig,
        *,
        streamer_name: str,
        window_start_sec: float,
        window_end_sec: float,
        transcript_text: str,
        chat_summary: str,
        audio_summary: str,
        preferred_categories: Optional[list[str]] = None,
    ) -> list[LLMCandidateMoment]:
        if config.provider != LLMProvider.ollama and not config.api_key:
            raise LLMConfigurationError(
                f"Не задан API-ключ для провайдера {config.provider.value}. "
                "Укажите ключ во вкладке «Настройки» или переключитесь на Ollama."
            )

        pref_hint = ""
        if preferred_categories:
            pref_hint = f"\nПриоритетные категории пользователя: {', '.join(preferred_categories)}."

        user_prompt = (
            f"Стример: {streamer_name}\n"
            f"Временное окно (секунды от начала источника): {window_start_sec:.1f} — {window_end_sec:.1f}\n"
            f"Активность чата: {chat_summary}\n"
            f"Динамика аудио: {audio_summary}"
            f"{pref_hint}\n\n"
            f"Расшифровка речи (таймкоды [MM:SS] внутри источника):\n"
            f"{transcript_text}\n\n"
            f"Указывай start_sec и end_sec в абсолютных секундах внутри диапазона "
            f"[{window_start_sec:.1f}, {window_end_sec:.1f}]."
        )

        raw_response = await self._call_with_retries(config, HIGHLIGHT_SYSTEM_PROMPT, user_prompt)
        data = extract_json_object(raw_response)

        moments: list[LLMCandidateMoment] = []
        for item in data.get("moments") or []:
            try:
                s_sec = float(item["start_sec"])
                e_sec = float(item["end_sec"])
                score = int(round(float(item.get("llm_score", 0))))
                title = str(item.get("title") or "Интересный момент").strip()[:120]
                reason = str(item.get("reason") or "").strip()[:500]
                category = _normalize_category(str(item.get("category") or "highlight"))
            except (KeyError, TypeError, ValueError):
                continue

            if e_sec <= s_sec or score < 35:
                continue

            # Защита от выхода за пределы окна
            s_sec = max(window_start_sec, min(s_sec, window_end_sec - 2.0))
            e_sec = min(window_end_sec, max(e_sec, s_sec + 3.0))
            score = max(1, min(100, score))

            moments.append(
                LLMCandidateMoment(
                    start_sec=s_sec,
                    end_sec=e_sec,
                    category=category,
                    llm_score=score,
                    title=title,
                    reason=reason or "ИИ выделил этот фрагмент как потенциально виральный.",
                )
            )
        return moments

    async def test_connection(self, config: LLMConfig) -> str:
        """Проверяет работоспособность выбранного LLM-провайдера и модели."""
        if config.provider != LLMProvider.ollama and not config.api_key:
            raise LLMConfigurationError("API-ключ не задан.")

        raw = await self._call_with_retries(
            config,
            'Ответь строго JSON объектом: {"status": "ok"}',
            "Проверка соединения. Верни JSON.",
            max_retries=1,
        )
        parsed = extract_json_object(raw)
        return str(parsed.get("status") or "ok")

    async def _call_with_retries(
        self,
        config: LLMConfig,
        system_prompt: str,
        user_prompt: str,
        max_retries: int = 2,
    ) -> str:
        last_exc: Optional[Exception] = None
        for attempt in range(max_retries + 1):
            try:
                if config.provider == LLMProvider.openai:
                    return await self._call_openai(config, system_prompt, user_prompt)
                if config.provider == LLMProvider.gemini:
                    return await self._call_gemini(config, system_prompt, user_prompt)
                if config.provider == LLMProvider.anthropic:
                    return await self._call_anthropic(config, system_prompt, user_prompt)
                if config.provider == LLMProvider.ollama:
                    return await self._call_ollama(config, system_prompt, user_prompt)
                raise LLMConfigurationError(f"Неподдерживаемый провайдер: {config.provider}")
            except httpx.HTTPStatusError as exc:
                last_exc = exc
                status = exc.response.status_code
                if status in (429, 500, 502, 503, 504) and attempt < max_retries:
                    await asyncio.sleep(2.0 * (attempt + 1))
                    continue
                raise LLMRequestError(
                    f"Ошибка LLM API ({status}): {exc.response.text[:400]}"
                ) from exc
            except (httpx.RequestError, ValueError) as exc:
                last_exc = exc
                if attempt < max_retries:
                    await asyncio.sleep(1.5 * (attempt + 1))
                    continue
                raise LLMRequestError(f"Сбой запроса к LLM ({config.provider.value}): {exc}") from exc

        raise LLMRequestError(f"Не удалось получить ответ от LLM: {last_exc}")

    async def _call_openai(self, config: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        base = (config.base_url or "https://api.openai.com/v1").rstrip("/")
        url = f"{base}/chat/completions"
        headers = {
            "Authorization": f"Bearer {config.api_key}",
            "Content-Type": "application/json",
        }
        body: dict[str, Any] = {
            "model": config.model or "gpt-4o-mini",
            "temperature": 0.25,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.post(url, headers=headers, json=body)
            resp.raise_for_status()
            payload = resp.json()
            return payload["choices"][0]["message"]["content"]

    async def _call_gemini(self, config: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        model_id = (config.model or "gemini-3.5-flash-lite").removeprefix("models/")
        base = (config.base_url or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
        url = f"{base}/models/{model_id}:generateContent"
        body = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.25,
                "responseMimeType": "application/json",
            },
        }
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.post(url, params={"key": config.api_key}, json=body)
            resp.raise_for_status()
            payload = resp.json()
            candidates = payload.get("candidates") or []
            if not candidates:
                raise ValueError(f"Gemini не вернула кандидатов: {payload}")
            parts = (candidates[0].get("content") or {}).get("parts") or []
            return "".join(p.get("text", "") for p in parts)

    async def _call_anthropic(self, config: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        base = (config.base_url or "https://api.anthropic.com/v1").rstrip("/")
        url = f"{base}/messages"
        headers = {
            "x-api-key": config.api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
        body = {
            "model": config.model or "claude-3-5-haiku-latest",
            "max_tokens": 2048,
            "temperature": 0.25,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        }
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.post(url, headers=headers, json=body)
            resp.raise_for_status()
            payload = resp.json()
            blocks = payload.get("content") or []
            return "".join(b.get("text", "") for b in blocks if b.get("type") == "text")

    async def _call_ollama(self, config: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        base = (config.base_url or "http://localhost:11434").rstrip("/")
        url = f"{base}/api/chat"
        body = {
            "model": config.model or "qwen2.5:14b",
            "stream": False,
            "format": "json",
            "options": {"temperature": 0.25},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        async with httpx.AsyncClient(timeout=max(self._timeout, 120.0)) as client:
            resp = await client.post(url, json=body)
            resp.raise_for_status()
            payload = resp.json()
            return (payload.get("message") or {}).get("content", "")
