"""The setup checklist shown on the Dashboard and the Settings page."""
import time

import config
import tools

_cache: dict = {}


def google_account(fresh: bool = False) -> str | None:
    """Signed-in Gmail address (cached 5 min so the app stays fast)."""
    if not tools.TOKEN_FILE.exists():
        return None
    key = tools.TOKEN_FILE.stat().st_mtime_ns
    hit = _cache.get("google")
    if not fresh and hit and hit[0] == key and time.time() - hit[1] < 300:
        return hit[2]
    account = tools.google_account()
    _cache["google"] = (key, time.time(), account)
    return account


def forget_google() -> None:
    _cache.pop("google", None)


def steps() -> list[dict]:
    """Each step: key, label, done, required, hint."""
    p = config.load_profile()
    key = {"groq": "GROQ_API_KEY", "gemini": "GOOGLE_API_KEY"}.get(config.LLM_PROVIDER)
    account = google_account()
    return [
        {"key": "model", "label": "AI model", "required": True,
         "done": not key or bool(config.env(key)), "hint": "Add a free Groq key"},
        {"key": "profile", "label": "Your profile", "required": True,
         "done": bool(config.clean(p.get("name")) and config.clean(p.get("summary"))),
         "hint": "Name and a 1-2 line summary"},
        {"key": "roles", "label": "CV links", "required": True,
         "done": bool(config.pick_link(p, "default", "cv")), "hint": "At least a default CV link"},
        {"key": "google", "label": "Google account", "required": True, "done": bool(account),
         "hint": f"Connected as {account}" if account else "Sign in with the agent Gmail"},
        {"key": "sheet", "label": "Tracker sheet", "required": True, "done": bool(config.SHEET_ID),
         "hint": "Create one with a click"},
        {"key": "langsmith", "label": "LangSmith", "required": False,
         "done": config.env_bool("LANGSMITH_TRACING", False) and bool(config.env("LANGSMITH_API_KEY")),
         "hint": "Optional - traces for debugging and interviews"},
    ]


def ready_for_live(s: list[dict] | None = None) -> bool:
    return all(x["done"] for x in (s or steps()) if x["required"])
