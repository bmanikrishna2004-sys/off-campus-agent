"""Settings, profile helpers and the LLM factory. Everything else imports from here.

All settings can be edited from the app (Settings page): it writes .env / profile.yaml and calls reload().
"""
import os
from functools import lru_cache
from pathlib import Path

import yaml
from dotenv import dotenv_values, load_dotenv

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
DATA_DIR.mkdir(exist_ok=True)
ENV_PATH = ROOT / ".env"
PROFILE_PATH = ROOT / "profile.yaml"
load_dotenv(ENV_PATH)

# Every setting the app manages, grouped as they are written to .env
ENV_GROUPS = {
    "LLM": ["LLM_PROVIDER", "GROQ_API_KEY", "GROQ_MODEL", "GOOGLE_API_KEY", "GEMINI_MODEL", "OLLAMA_MODEL",
            "FALLBACK_TO_OLLAMA", "LLM_CONCURRENCY"],
    "LangSmith": ["LANGSMITH_TRACING", "LANGSMITH_API_KEY", "LANGSMITH_PROJECT"],
    "Rules": ["MAX_POST_AGE_DAYS", "DAILY_SEND_CAP", "FOLLOWUP_DAYS", "DRY_RUN"],
    "Google": ["SHEET_ID", "SHEET_TAB", "GMAIL_LABELS"],
    "MCP": ["USE_MCP"],
}
ENV_KEYS = [k for keys in ENV_GROUPS.values() for k in keys]
SECRET_KEYS = {"GROQ_API_KEY", "GOOGLE_API_KEY", "LANGSMITH_API_KEY"}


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


def _load_settings() -> None:
    global LLM_PROVIDER, MAX_POST_AGE_DAYS, DAILY_SEND_CAP, DRY_RUN, USE_MCP, SHEET_ID, SHEET_TAB, \
        GMAIL_LABELS, LLM_CONCURRENCY, FOLLOWUP_DAYS
    LLM_PROVIDER = env("LLM_PROVIDER", "groq").lower()
    MAX_POST_AGE_DAYS = env_int("MAX_POST_AGE_DAYS", 2)
    DAILY_SEND_CAP = env_int("DAILY_SEND_CAP", 10)
    FOLLOWUP_DAYS = env_int("FOLLOWUP_DAYS", 7)
    DRY_RUN = env_bool("DRY_RUN", True)
    USE_MCP = env_bool("USE_MCP", True)
    SHEET_ID = env("SHEET_ID")
    SHEET_TAB = env("SHEET_TAB", "Applications")
    GMAIL_LABELS = [x.strip() for x in env("GMAIL_LABELS", "job-alerts,job-leads").split(",") if x.strip()]
    LLM_CONCURRENCY = env_int("LLM_CONCURRENCY", 1 if LLM_PROVIDER == "ollama" else 4)


_load_settings()


def reload() -> None:
    """Re-read .env into os.environ and every setting above, and reset cached clients."""
    values = dotenv_values(ENV_PATH) if ENV_PATH.exists() else {}
    for k in ENV_KEYS:
        if values.get(k):
            os.environ[k] = str(values[k])
        else:
            os.environ.pop(k, None)
    _load_settings()
    get_llm.cache_clear()
    try:  # LangSmith caches env lookups and its client; reset so tracing changes apply immediately
        import langsmith.run_trees as rt
        import langsmith.utils as lu
        lu.get_env_var.cache_clear()
        lu.get_tracer_project.cache_clear()
        rt._CLIENT = None
    except Exception:
        pass


def save_env(updates: dict) -> None:
    """Merge updates into .env (empty string = remove) and reload."""
    current = {k: v for k, v in (dotenv_values(ENV_PATH) if ENV_PATH.exists() else {}).items() if v is not None}
    for k, v in updates.items():
        v = "" if v is None else str(v).strip()
        if v:
            current[k] = v
        else:
            current.pop(k, None)
    lines = ["# Managed by the Placement Agent app (Settings page). Editing by hand also works.", ""]
    for group, keys in ENV_GROUPS.items():
        lines.append(f"# ---- {group} ----")
        lines += [f"{k}={current[k]}" for k in keys if k in current]
        lines.append("")
    extra = [k for k in current if k not in ENV_KEYS]
    if extra:
        lines += ["# ---- Other ----"] + [f"{k}={current[k]}" for k in extra]
    ENV_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    reload()


# ---------------- profile ----------------
def clean(v) -> str | None:
    """Return the value, or None if empty / still a placeholder."""
    if v is None:
        return None
    s = str(v).strip()
    return None if not s or "EDIT-ME" in s else s


def load_profile() -> dict:
    if not PROFILE_PATH.exists():
        return {}
    return _load_profile_cached(PROFILE_PATH.stat().st_mtime_ns)  # reloads automatically when the file changes


@lru_cache(maxsize=4)
def _load_profile_cached(_mtime: int) -> dict:
    with open(PROFILE_PATH, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def save_profile(p: dict) -> None:
    header = "# Managed by the Placement Agent app (Settings page). Editing by hand also works.\n"
    PROFILE_PATH.write_text(header + yaml.safe_dump(p, sort_keys=False, allow_unicode=True, width=110),
                            encoding="utf-8")
    _load_profile_cached.cache_clear()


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
