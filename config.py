"""Settings, profile helpers and the LLM factory. Everything else imports from here."""
import os
from functools import lru_cache
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
DATA_DIR.mkdir(exist_ok=True)
load_dotenv(ROOT / ".env")


def env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def env_bool(name: str, default: bool) -> bool:
    v = env(name)
    return default if not v else v.lower() in ("1", "true", "yes", "y", "on")


def env_int(name: str, default: int) -> int:
    try:
        return int(env(name) or default)
    except ValueError:
        return default


LLM_PROVIDER = env("LLM_PROVIDER", "groq").lower()
MAX_POST_AGE_DAYS = env_int("MAX_POST_AGE_DAYS", 2)
DAILY_SEND_CAP = env_int("DAILY_SEND_CAP", 10)
DRY_RUN = env_bool("DRY_RUN", True)
USE_MCP = env_bool("USE_MCP", True)
SHEET_ID = env("SHEET_ID")
SHEET_TAB = env("SHEET_TAB", "Applications")
GMAIL_LABELS = [x.strip() for x in env("GMAIL_LABELS", "job-alerts,job-leads").split(",") if x.strip()]
LLM_CONCURRENCY = env_int("LLM_CONCURRENCY", 1 if LLM_PROVIDER == "ollama" else 4)


# ---------------- profile ----------------
def clean(v) -> str | None:
    """Return the value, or None if empty / still a placeholder."""
    if v is None:
        return None
    s = str(v).strip()
    return None if not s or "EDIT-ME" in s else s


def load_profile() -> dict:
    path = ROOT / "profile.yaml"
    return _load_profile_cached(path.stat().st_mtime)  # reloads automatically when you save the file


@lru_cache(maxsize=4)
def _load_profile_cached(_mtime: float) -> dict:
    with open(ROOT / "profile.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def role_options(p: dict) -> dict:
    """{role_key: description} for every role except 'default'."""
    return {k: (v or {}).get("description", k) for k, v in (p.get("roles") or {}).items() if k != "default"}


def pick_link(p: dict, focus: str, kind: str) -> str | None:
    """kind = 'cv' or 'cover_letter'. The role's link, else roles.default's."""
    roles = p.get("roles") or {}
    return clean((roles.get(focus) or {}).get(kind)) or clean((roles.get("default") or {}).get(kind))


def profile_problems(p: dict) -> list[str]:
    issues = []
    for field in ("name", "summary"):
        if not clean(p.get(field)):
            issues.append(f"Fill `{field}` in profile.yaml")
    if not pick_link(p, "default", "cv"):
        issues.append("Set roles.default.cv in profile.yaml")
    return issues


# ---------------- LLM ----------------
def _ollama(json_mode: bool):
    from langchain_ollama import ChatOllama

    return ChatOllama(
        model=env("OLLAMA_MODEL", "qwen2.5:3b"),
        temperature=0.2,
        num_ctx=4096,  # small context = less RAM on an 8 GB laptop
        format="json" if json_mode else None,
        keep_alive="10m",
    )


def _primary(json_mode: bool):
    if LLM_PROVIDER == "groq":
        from langchain_groq import ChatGroq

        kwargs = {"response_format": {"type": "json_object"}} if json_mode else {}
        return ChatGroq(model=env("GROQ_MODEL", "openai/gpt-oss-120b"), temperature=0.2,
                        max_retries=4, request_timeout=60, model_kwargs=kwargs)
    if LLM_PROVIDER == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(model=env("GEMINI_MODEL", "gemini-flash-latest"), temperature=0.2,
                                      max_retries=4, timeout=60,
                                      response_mime_type="application/json" if json_mode else None)
    if LLM_PROVIDER == "ollama":
        return _ollama(json_mode)
    raise ValueError(f"Unknown LLM_PROVIDER={LLM_PROVIDER!r}. Use groq, gemini or ollama.")


@lru_cache(maxsize=2)
def get_llm(json_mode: bool = True):
    llm = _primary(json_mode)
    if LLM_PROVIDER != "ollama" and env_bool("FALLBACK_TO_OLLAMA", False):
        llm = llm.with_fallbacks([_ollama(json_mode)])
    return llm


def llm_label() -> str:
    model = {"groq": env("GROQ_MODEL", "openai/gpt-oss-120b"),
             "gemini": env("GEMINI_MODEL", "gemini-flash-latest"),
             "ollama": env("OLLAMA_MODEL", "qwen2.5:3b")}.get(LLM_PROVIDER, "?")
    return f"{LLM_PROVIDER} · {model}"
