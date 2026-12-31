"""Whose model answers when there is no CLI: a company's API, or a server on this machine.

Two forms cover nearly all of them. `chat` is OpenAI's chat completions, which most others copied. `messages` is
Anthropic's own; Claude is asked through it because its prompt cache isn't reachable through the other form, and a session
that lasts a day is read again at every step."""
from __future__ import annotations

import os
from dataclasses import dataclass

from .. import paths


@dataclass(frozen=True)
class Provider:
    name: str               # as in AGENT_API_PROVIDER
    title: str
    url: str
    wire: str = "chat"      # chat or messages
    key_env: str = ""       # the usual name of its key in the environment
    key_page: str = ""
    local: bool = False
    note: str = ""


ALL = {p.name: p for p in (
    Provider("anthropic", "Anthropic (Claude)", "https://api.anthropic.com/v1", "messages", "ANTHROPIC_API_KEY",
             "https://platform.claude.com/settings/keys"),
    Provider("openai", "OpenAI", "https://api.openai.com/v1", key_env="OPENAI_API_KEY", key_page="https://platform.openai.com/api-keys"),
    Provider("gemini", "Google (Gemini)", "https://generativelanguage.googleapis.com/v1beta/openai", key_env="GEMINI_API_KEY",
             key_page="https://aistudio.google.com/apikey"),
    Provider("xai", "xAI (Grok)", "https://api.x.ai/v1", key_env="XAI_API_KEY", key_page="https://console.x.ai"),
    Provider("openrouter", "OpenRouter", "https://openrouter.ai/api/v1", key_env="OPENROUTER_API_KEY",
             key_page="https://openrouter.ai/settings/keys", note="one key for several hundred models of many makers"),
    Provider("mistral", "Mistral", "https://api.mistral.ai/v1", key_env="MISTRAL_API_KEY", key_page="https://console.mistral.ai/api-keys"),
    Provider("deepseek", "DeepSeek", "https://api.deepseek.com", key_env="DEEPSEEK_API_KEY",
             key_page="https://platform.deepseek.com/api_keys"),
    Provider("moonshot", "Moonshot (Kimi)", "https://api.moonshot.ai/v1", key_env="MOONSHOT_API_KEY",
             key_page="https://platform.moonshot.ai/console/api-keys"),
    Provider("ollama", "Ollama, on this machine", "http://localhost:11434/v1", local=True,
             note="gives a model 4,096 tokens unless told otherwise, on a card with less than 24 GB; an agent needs 64,000"),
    Provider("lmstudio", "LM Studio, on this machine", "http://localhost:1234/v1", local=True,
             note="set the context length when loading the model"),
    Provider("llamacpp", "llama.cpp's server, on this machine", "http://localhost:8080/v1", local=True,
             note="start it with --jinja, or tools don't work"),
    Provider("custom", "Any other server that speaks OpenAI's chat completions", "", key_env="AGENT_API_KEY",
             note="set AGENT_API_URL"),
)}


def active() -> Provider | None:
    return ALL.get(paths.get("AGENT_API_PROVIDER").strip().lower())


def url(p: Provider) -> str:
    return (paths.get("AGENT_API_URL") or p.url).rstrip("/")


def key(p: Provider) -> str:
    return paths.get("AGENT_API_KEY") or (os.environ.get(p.key_env, "") if p.key_env else "")


def headers(wire: str, secret: str) -> dict[str, str]:
    if wire == "messages":
        return {"anthropic-version": "2023-06-01", **({"x-api-key": secret} if secret else {})}
    return {"Authorization": f"Bearer {secret}"} if secret else {}


@dataclass(frozen=True)
class Mind:
    id: str
    title: str = ""
    window: int = 0             # tokens it can hold; 0 = the provider doesn't say
    tools: bool | None = None   # whether it can call tools; None = the provider doesn't say


def _get(client, address: str) -> dict:
    r = client.get(address)
    r.raise_for_status()
    return r.json()


def minds(p: Provider, address: str, secret: str, wire: str = "") -> list[Mind]:
    """What this key can choose from. Raises httpx.HTTPError; a wrong key is a status of 401 or 403."""
    import httpx
    with httpx.Client(timeout=20, headers=headers(wire or p.wire, secret)) as c:
        rows = _get(c, address + "/models" + ("?limit=1000" if (wire or p.wire) == "messages" else ""))
    out = []
    for m in rows.get("data") or rows.get("models") or []:
        name = str(m.get("id") or m.get("name") or "").removeprefix("models/")
        if not name:
            continue
        can = m.get("supported_parameters")
        window = next((int(m[k]) for k in ("context_length", "max_input_tokens", "max_context_length", "max_model_len", "context_window")
                       if isinstance(m.get(k), (int, float)) and m[k]), 0)
        out.append(Mind(name, str(m.get("display_name") or m.get("name") or "").removeprefix("models/"), window,
                        "tools" in can if isinstance(can, list) else None))
    return sorted(out, key=lambda m: m.id)


def window(p: Provider, address: str, secret: str, mind: str) -> int:
    """How many tokens this server gives this mind now, 0 when it can't be told. For the ones on this machine that is a
    setting, and usually less than the model could hold. Ollama knows it only of a model that is loaded, so it is loaded."""
    import httpx
    root = address.removesuffix("/v1")
    try:
        with httpx.Client(timeout=10, headers=headers(p.wire, secret)) as c:
            if p.name == "ollama":
                def running() -> int:
                    return next((int(m.get("context_length") or 0) for m in _get(c, root + "/api/ps").get("models") or []
                                 if mind in (m.get("name"), m.get("model"), str(m.get("name")).removesuffix(":latest"))), 0)
                if not (n := running()):
                    c.post(root + "/api/generate", json={"model": mind}, timeout=300)          # loads it and says nothing
                    n = running()
                return n
            if p.name == "lmstudio":
                m = _get(c, f"{root}/api/v0/models/{mind}")
                return int(m.get("loaded_context_length") or 0)
            if p.name == "llamacpp":
                return int((_get(c, root + "/props").get("default_generation_settings") or {}).get("n_ctx") or 0)
    except (httpx.HTTPError, ValueError, TypeError, AttributeError):
        return 0
    try:
        return next((m.window for m in minds(p, address, secret) if m.id == mind), 0)
    except httpx.HTTPError:
        return 0


def answering(p: Provider) -> bool:
    """Whether a server on this machine is there."""
    import httpx
    try:
        return httpx.get(url(p) + "/models", timeout=httpx.Timeout(1.5, connect=0.4)).status_code < 500
    except httpx.HTTPError:
        return False
