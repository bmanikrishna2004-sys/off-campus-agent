"""MCP server: exposes Gmail + Sheets actions as tools any MCP client can call.

The Streamlit app starts it automatically (USE_MCP=true). To inspect it yourself:
    mcp dev mcp_server.py      (opens the MCP Inspector, needs `pip install "mcp[cli]"`)
Never print() in this file: stdout is the MCP channel.
"""
try:                                   # mcp 2.x
    from mcp.server.mcpserver import MCPServer as Server
except ImportError:                    # mcp 1.x
    from mcp.server.fastmcp import FastMCP as Server

import functools

import tools

server = Server("placement-tools")


def safe(fn):
    """Turn crashes into {"ok": False, "error": ...} so the app can show a readable message."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    return wrapper


@server.tool()
@safe
def send_email(to: str, subject: str, body: str, thread_id: str = "") -> dict:
    """Send ONE email the human has already approved (thread_id = reply in that thread).
    Obeys DRY_RUN and DAILY_SEND_CAP."""
    return tools.send_email(to, subject, body, thread_id)


@server.tool()
@safe
def log_rows(rows: list[dict]) -> dict:
    """Append application rows to the Google Sheet tracker."""
    return tools.log_rows(rows)


@server.tool()
@safe
def update_rows(updates: list[dict]) -> dict:
    """Update Status / Notes of tracker rows matched by Fingerprint (e.g. Interview, Rejected, Offer)."""
    return tools.update_rows(updates)


@server.tool()
@safe
def check_replies() -> dict:
    """Check Gmail threads of sent applications and mark rows Replied or Bounced."""
    return tools.check_replies()


@server.tool()
@safe
def fetch_gmail_posts(max_per_label: int = 25) -> dict:
    """Queue job posts from unread mails under the configured Gmail labels (job alerts, friend's forwards)."""
    return tools.fetch_gmail_posts(max_per_label)


if __name__ == "__main__":
    server.run()
