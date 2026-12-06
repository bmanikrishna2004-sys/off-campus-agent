"""Health check. Run `python doctor.py` whenever something breaks; it tells you which step and how to fix it."""
import importlib
import importlib.metadata
import os
import sys
import time

sys.stdout.reconfigure(errors="replace")  # Windows consoles without emoji support
OK, BAD, WARN = "✅", "❌", "⚠️ "
problems = 0


def check(name, fn):
    global problems
    try:
        msg = fn()
        print(f"{OK} {name}" + (f": {msg}" if msg else ""))
    except Warning as w:
        print(f"{WARN}{name}: {w}")
    except Exception as e:
        problems += 1
        print(f"{BAD} {name}: {type(e).__name__}: {e}")


def python_version():
    if sys.version_info < (3, 10):
        raise RuntimeError(f"Python {sys.version.split()[0]} is too old. Install Python 3.11 or 3.12.")
    if sys.prefix == sys.base_prefix:
        raise Warning("Not inside the .venv. Run: .venv\\Scripts\\activate")
    return sys.version.split()[0]


def packages():
    missing = []
    for mod in ["langgraph", "langchain_core", "langsmith", "dotenv", "yaml", "mcp", "streamlit", "pandas",
                "googleapiclient", "google_auth_oauthlib", "pyperclip"]:
        try:
            importlib.import_module(mod)
        except ImportError:
            missing.append(mod)
    if missing:
        raise RuntimeError(f"missing {missing}. Run: pip install -r requirements.txt")
    return f"all installed (mcp {importlib.metadata.version('mcp')}, langgraph {importlib.metadata.version('langgraph')})"


def env_file():
    import config
    if not (config.ROOT / ".env").exists():
        raise RuntimeError("No .env file. Copy .env.example to .env and fill it in.")
    key = {"groq": "GROQ_API_KEY", "gemini": "GOOGLE_API_KEY"}.get(config.LLM_PROVIDER)
    if key and not config.env(key):
        raise RuntimeError(f"LLM_PROVIDER={config.LLM_PROVIDER} but {key} is empty in .env")
    return f"provider={config.LLM_PROVIDER}, dry_run={config.DRY_RUN}, cap={config.DAILY_SEND_CAP}"


def llm():
    import config
    from agent import ask_llm
    t = time.time()
    try:
        out = ask_llm('Return ONLY this JSON: {"ok": true}')
    except Exception as e:
        msg = str(e).lower()
        if any(w in msg for w in ("decommission", "not found", "does not exist", "404", "model_not_found")):
            raise RuntimeError(f"model name is retired/wrong. Change the *_MODEL line in .env. ({str(e)[:120]})")
        if any(w in msg for w in ("401", "invalid api key", "api_key", "permission")):
            raise RuntimeError(f"API key rejected - check it in .env. ({str(e)[:120]})")
        raise
    if out.get("ok") is not True:
        raise RuntimeError(f"unexpected reply {out}")
    return f"{config.llm_label()} answered in {time.time() - t:.1f}s"


def ollama_fallback():
    import config
    if config.LLM_PROVIDER != "ollama" and not config.env_bool("FALLBACK_TO_OLLAMA", False):
        return "not used"
    import urllib.request
    try:
        urllib.request.urlopen("http://localhost:11434/api/tags", timeout=3)
    except Exception:
        raise RuntimeError("Ollama is not running. Open the Ollama app or run `ollama serve`.")
    return "running"


def profile():
    import config
    issues = config.profile_problems(config.load_profile())
    if issues:
        raise Warning("; ".join(issues))
    return f"roles: {', '.join(config.role_options(config.load_profile()))}"


def langsmith():
    import config
    if not config.env_bool("LANGSMITH_TRACING", False):
        raise Warning("LANGSMITH_TRACING is off - no traces will be recorded")
    if not config.env("LANGSMITH_API_KEY"):
        raise RuntimeError("LANGSMITH_TRACING=true but LANGSMITH_API_KEY is empty")
    from langsmith import Client
    Client().list_projects(limit=1).__next__()
    return f"key works, project '{config.env('LANGSMITH_PROJECT', 'default')}'"


def google():
    import config
    import tools
    if not tools.CREDS_FILE.exists():
        raise RuntimeError("credentials.json missing (README step 4)")
    me = tools.gmail().users().getProfile(userId="me").execute()["emailAddress"]
    msg = f"Gmail signed in as {me}"
    if config.SHEET_ID:
        title = tools.sheets().get(spreadsheetId=config.SHEET_ID).execute()["properties"]["title"]
        msg += f"; sheet '{title}' reachable"
    else:
        raise Warning(msg + "; SHEET_ID is empty in .env")
    return msg


def mcp_server():
    import asyncio
    import mcp_client
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def names():
        params = StdioServerParameters(command=sys.executable, args=[str(mcp_client.config.ROOT / "mcp_server.py")],
                                        env=dict(os.environ))
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                return [t.name for t in (await s.list_tools()).tools]
    return ", ".join(asyncio.run(asyncio.wait_for(names(), 30)))


if __name__ == "__main__":
    for name, fn in [("Python", python_version), ("Packages", packages), (".env", env_file), ("LLM", llm),
                     ("Ollama", ollama_fallback), ("profile.yaml", profile), ("LangSmith", langsmith),
                     ("Google (Gmail + Sheet)", google), ("MCP server", mcp_server)]:
        check(name, fn)
    print("\nAll good - run: streamlit run app.py" if not problems else
          f"\n{problems} problem(s). Fix the ❌ lines top to bottom, then run this again.")
