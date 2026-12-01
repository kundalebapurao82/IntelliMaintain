"""LLM provider factory (LangChain chat models).

Provider selection (LLM_PROVIDER=auto): the first configured of
    ANTHROPIC_API_KEY -> Claude (claude-opus-5)
    GROQ_API_KEY      -> Groq (llama-3.3-70b-versatile, free tier available)
    OPENAI_API_KEY    -> OpenAI
    GOOGLE_API_KEY    -> Gemini (needs langchain-google-genai)
    Ollama running    -> local open model (needs langchain-ollama), fully offline
otherwise the agent runs in "offline analysis" mode: the same tools and RAG retrieval,
with deterministic, template-based answers (no generative model).
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass

import httpx

from intellimaintain.common.config import Settings

log = logging.getLogger("agent.llm")

DEFAULT_MODELS = {
    "anthropic": "claude-opus-5",
    "groq": "openai/gpt-oss-120b",
    "openai": "gpt-4.1-mini",
    "google": "gemini-2.5-flash",
    "ollama": "qwen2.5:7b",
}


@dataclass
class LLMInfo:
    provider: str
    model: str
    llm: object | None
    error: str = ""


def _ollama_up(url: str) -> bool:
    try:
        return httpx.get(f"{url}/api/tags", timeout=1.5).status_code == 200
    except Exception:
        return False


def _key(settings: Settings, name: str) -> str:
    # pydantic-settings reads .env into Settings only for declared fields, so also look at
    # the environment and the .env file directly for provider keys
    val = os.environ.get(name, "")
    if not val:
        env_file = settings.model_config.get("env_file")
        if env_file and os.path.exists(env_file):
            for line in open(env_file, encoding="utf-8"):
                if line.strip().startswith(f"{name}="):
                    val = line.split("=", 1)[1].strip().strip('"')
                    if val:
                        os.environ[name] = val
    return val


def create_llm(settings: Settings) -> LLMInfo:
    provider = settings.llm_provider.lower()
    if provider == "auto":
        if _key(settings, "ANTHROPIC_API_KEY"):
            provider = "anthropic"
        elif _key(settings, "GROQ_API_KEY"):
            provider = "groq"
        elif _key(settings, "OPENAI_API_KEY"):
            provider = "openai"
        elif _key(settings, "GOOGLE_API_KEY"):
            provider = "google"
        elif _ollama_up(settings.ollama_base_url):
            provider = "ollama"
        else:
            provider = "offline"
    if provider == "offline":
        return LLMInfo("offline", "rule-based analyst", None)

    model = settings.llm_model or DEFAULT_MODELS.get(provider, "")
    try:
        if provider == "anthropic":
            from langchain_anthropic import ChatAnthropic

            _key(settings, "ANTHROPIC_API_KEY")
            kwargs: dict = {"model": model, "max_tokens": settings.llm_max_tokens, "max_retries": 2}
            if settings.anthropic_server_fallbacks and model in ("claude-opus-5", "claude-fable-5-1"):
                # server-side fallback when a request is declined by safety classifiers
                kwargs["betas"] = ["server-side-fallback-2026-07-01"]
                kwargs["model_kwargs"] = {"extra_body": {"fallbacks": "default"}}
            llm = ChatAnthropic(**kwargs)
        elif provider == "groq":
            from langchain_groq import ChatGroq

            _key(settings, "GROQ_API_KEY")
            llm = ChatGroq(model=model, temperature=0.2, max_tokens=settings.llm_max_tokens)
        elif provider == "openai":
            from langchain_openai import ChatOpenAI

            _key(settings, "OPENAI_API_KEY")
            llm = ChatOpenAI(model=model, temperature=0.2, max_tokens=settings.llm_max_tokens)
        elif provider == "google":
            from langchain_google_genai import ChatGoogleGenerativeAI

            _key(settings, "GOOGLE_API_KEY")
            llm = ChatGoogleGenerativeAI(model=model, temperature=0.2)
        elif provider == "ollama":
            from langchain_ollama import ChatOllama

            llm = ChatOllama(model=model, base_url=settings.ollama_base_url, temperature=0.2)
        else:
            return LLMInfo("offline", "rule-based analyst", None, f"unknown provider '{provider}'")
    except Exception as exc:
        log.warning("LLM provider %s unavailable (%s) - using offline analyst", provider, exc)
        return LLMInfo("offline", "rule-based analyst", None, f"{provider}: {exc}")
    log.info("GenAI agent using %s / %s", provider, model)
    return LLMInfo(provider, model, llm)
