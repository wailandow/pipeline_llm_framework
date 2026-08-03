"""
core/llm_client.py

Универсальный LLM-клиент с fallback по списку эндпойнтов.
Работает с любым OpenAI-совместимым API (/chat/completions).

Намеренно НЕ содержит промтов и разбора ответа — это дело конкретного
узла. Один и тот же класс используют разные узлы разных проектов:
каждый создаёт свой LLMClient со своим списком эндпойнтов (модель,
base_url, ключ, fallback-цепочка) при сборке графа — обычно из
конфигурации, загруженной через core/config.py.
"""
from __future__ import annotations

import logging
from typing import Any

import httpx

log = logging.getLogger("llm_client")


class LLMClient:
    def __init__(self, endpoints: list[dict[str, Any]]):
        """
        endpoints — список конфигураций в порядке приоритета:
            [{"label": "primary",  "base_url": "...", "model": "...",
              "api_key": "...", "max_tokens": 1200, "temperature": 0.2},
             {"label": "fallback", ...}, ...]

        Эндпойнт без api_key пропускается — так работает переключение
        на резервную модель без правки кода: значение api_key приходит
        из ${VAR} в config.yaml (core/config.py разворачивает плейсхолдер
        из .env/окружения); если переменная не задана — этот эндпойнт
        просто не участвует в цепочке.
        """
        if not endpoints:
            raise ValueError("нужен хотя бы один LLM-эндпойнт")
        self._endpoints = endpoints

    def complete(self, messages: list[dict[str, str]]) -> tuple[str, str]:
        """
        Перебирает эндпойнты по порядку. Возвращает (raw_text, model_name)
        от первого, который отработал успешно. Если все упали — RuntimeError
        (текст исключения содержит причину последней попытки).
        """
        last_exc: Exception | None = None
        for ep in self._endpoints:
            label = ep.get("label", ep.get("model", "?"))
            if not ep.get("api_key"):
                log.debug("Пропуск %s LLM — нет api_key", label)
                continue
            try:
                log.info("-> %s LLM [%s]", label, ep["model"])
                raw, model = self._call(ep, messages)
                log.info("OK ответ получен от %s", label)
                return raw, model
            except Exception as exc:
                log.warning("FAIL %s LLM ошибка: %s", label, exc)
                last_exc = exc

        raise RuntimeError(f"Все LLM-эндпойнты недоступны: {last_exc}")

    @staticmethod
    def _call(ep: dict[str, Any], messages: list[dict[str, str]]) -> tuple[str, str]:
        url = ep["base_url"].rstrip("/") + "/chat/completions"
        payload = {
            "model": ep["model"],
            "messages": messages,
            "max_tokens": ep.get("max_tokens", 1200),
            "temperature": ep.get("temperature", 0.2),
        }
        headers = {
            "Authorization": f"Bearer {ep['api_key']}",
            "Content-Type": "application/json",
        }
        with httpx.Client(timeout=ep.get("timeout", 90)) as client:
            resp = client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()
        content = data["choices"][0]["message"]["content"]
        model_name = data.get("model", ep["model"])
        return content, model_name
