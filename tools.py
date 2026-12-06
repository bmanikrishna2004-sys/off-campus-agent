"""The real-world actions: Gmail (send, read alerts, check replies) and Google Sheets (tracker).

These plain functions are exposed to the agent through mcp_server.py.
One-time Google login:  python tools.py auth
"""
import base64
import html
import re
import sys
from datetime import date, datetime
from email.mime.text import MIMEText
from functools import lru_cache

import config
import store

SCOPES = [
    "https://www.googleapis.com/auth/gmail.modify",   # read alerts + mark them read + read replies
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/spreadsheets",
]
CREDS_FILE, TOKEN_FILE = config.ROOT / "credentials.json", config.ROOT / "token.json"
HEADERS = ["Date", "Company", "Role", "Focus", "Method", "To / Link", "Status", "Thread ID",
           "Last checked", "Notes", "Fingerprint"]
EMAIL_OK = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")


# ---------------- Google auth ----------------
def auth() -> str:
    """Open the browser for Google sign-in and save token.json. Returns the signed-in address."""
    from google_auth_oauthlib.flow import InstalledAppFlow

    if not CREDS_FILE.exists():
        raise RuntimeError("credentials.json not found. Upload it in Settings → Google.")
    flow = InstalledAppFlow.from_client_secrets_file(str(CREDS_FILE), SCOPES)
    creds = flow.run_local_server(port=0, prompt="consent", timeout_seconds=300)
    TOKEN_FILE.write_text(creds.to_json())
    reset_google()
    return gmail().users().getProfile(userId="me").execute()["emailAddress"]


def reset_google() -> None:
    """Forget cached credentials/services (after sign-in or sign-out)."""
    for f in (_creds, gmail, sheets):
        f.cache_clear()


def google_account() -> str | None:
    """Signed-in Gmail address, or None if not connected / token invalid."""
    try:
        return gmail().users().getProfile(userId="me").execute()["emailAddress"]
    except Exception:
        return None


def create_tracker_sheet(title: str = "Placement Tracker") -> str:
    """Create a new Google Sheet with the tracker tab and headers. Returns its ID."""
    sheet = sheets().create(body={"properties": {"title": title},
                                  "sheets": [{"properties": {"title": config.SHEET_TAB}}]}).execute()
    sid = sheet["spreadsheetId"]
    sheets().values().update(spreadsheetId=sid, range=f"'{config.SHEET_TAB}'!A1", valueInputOption="RAW",
                             body={"values": [HEADERS]}).execute()
    return sid


def ensure_gmail_labels() -> list[str]:
    """Create the GMAIL_LABELS in Gmail if missing. Returns the labels it created."""
    existing = {lb["name"].lower() for lb in gmail().users().labels().list(userId="me").execute()["labels"]}
    made = []
    for name in config.GMAIL_LABELS:
        if name.lower() not in existing:
            gmail().users().labels().create(userId="me", body={
                "name": name, "labelListVisibility": "labelShow", "messageListVisibility": "show"}).execute()
            made.append(name)
    return made


@lru_cache(maxsize=1)
def _creds():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    if not TOKEN_FILE.exists():
        raise RuntimeError("Not signed in to Google. Use Settings → Google → Sign in")
    creds = Credentials.from_authorized_user_file(str(TOKEN_FILE))
    if not set(SCOPES) <= set(creds.scopes or []):
        raise RuntimeError("Google sign-in is from an older version. "
                           "Sign in again in Settings → Google")
    if not creds.valid:
        creds.refresh(Request())
        TOKEN_FILE.write_text(creds.to_json())
    return creds


@lru_cache(maxsize=1)
def gmail():
    from googleapiclient.discovery import build
    return build("gmail", "v1", credentials=_creds(), cache_discovery=False)


@lru_cache(maxsize=1)
def sheets():
    from googleapiclient.discovery import build
    return build("sheets", "v4", credentials=_creds(), cache_discovery=False).spreadsheets()


# ---------------- tool 1: send ----------------
def send_email(to: str, subject: str, body: str, thread_id: str = "") -> dict:
    """Send one approved email. With thread_id it is sent as a reply in that thread (follow-ups).
    Respects DRY_RUN and DAILY_SEND_CAP."""
    to = to.strip()
    if not EMAIL_OK.match(to):
        return {"ok": False, "error": f"Not a valid email: {to!r}"}
    if store.sent_today() >= config.DAILY_SEND_CAP:
        return {"ok": False, "error": f"Daily cap of {config.DAILY_SEND_CAP} reached. Try tomorrow."}
    if config.DRY_RUN:
        return {"ok": True, "dry_run": True, "thread_id": ""}
    msg = MIMEText(body)
    msg["to"], msg["subject"] = to, subject
    payload = {}
    if thread_id:  # reply in the same thread so the recruiter sees the whole conversation
        thread = gmail().users().threads().get(userId="me", id=thread_id, format="metadata",
                                               metadataHeaders=["Message-ID", "Message-Id"]).execute()
        last = thread["messages"][-1]["payload"].get("headers", [])
        mid = next((h["value"] for h in last if h["name"].lower() == "message-id"), "")
        if mid:
            msg["In-Reply-To"] = msg["References"] = mid
        payload["threadId"] = thread_id
    payload["raw"] = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    sent = gmail().users().messages().send(userId="me", body=payload).execute()
    return {"ok": True, "dry_run": False, "thread_id": sent["threadId"]}


# ---------------- tool 2: sheet tracker ----------------
def _ensure_tab() -> None:
    meta = sheets().get(spreadsheetId=config.SHEET_ID).execute()
    titles = [s["properties"]["title"] for s in meta["sheets"]]
    if config.SHEET_TAB not in titles:
        sheets().batchUpdate(spreadsheetId=config.SHEET_ID, body={
            "requests": [{"addSheet": {"properties": {"title": config.SHEET_TAB}}}]}).execute()
    first = sheets().values().get(spreadsheetId=config.SHEET_ID, range=f"'{config.SHEET_TAB}'!A1:K1").execute()
    if not first.get("values"):
        sheets().values().update(spreadsheetId=config.SHEET_ID, range=f"'{config.SHEET_TAB}'!A1",
                                 valueInputOption="RAW", body={"values": [HEADERS]}).execute()


def log_rows(rows: list[dict]) -> dict:
    """Append rows to the tracker sheet. Each row is a dict keyed by HEADERS (missing keys = blank)."""
    if not rows:
        return {"ok": True, "logged": 0}
    if config.DRY_RUN:
        return {"ok": True, "dry_run": True, "logged": 0, "would_log": len(rows)}
    if not config.SHEET_ID:
        return {"ok": False, "error": "No tracker sheet yet - create one in Settings → Google"}
    _ensure_tab()
    today = date.today().isoformat()
    values = [[str(r.get(h, today if h == "Date" else "") or "") for h in HEADERS] for r in rows]
    sheets().values().append(spreadsheetId=config.SHEET_ID, range=f"'{config.SHEET_TAB}'!A1",
                             valueInputOption="USER_ENTERED", insertDataOption="INSERT_ROWS",
                             body={"values": values}).execute()
    return {"ok": True, "logged": len(values)}


# ---------------- tool 3: replies ----------------
def check_replies() -> dict:
    """For every row with Status Applied/Sent, look at its Gmail thread and mark Replied / Bounced."""
    if not config.SHEET_ID:
        return {"ok": False, "error": "No tracker sheet yet - create one in Settings → Google"}
    _ensure_tab()
    me = gmail().users().getProfile(userId="me").execute()["emailAddress"].lower()
    rows = sheets().values().get(spreadsheetId=config.SHEET_ID,
                                 range=f"'{config.SHEET_TAB}'!A2:K").execute().get("values", [])
    col = {h: i for i, h in enumerate(HEADERS)}
    updates, found, now = [], [], datetime.now().strftime("%Y-%m-%d %H:%M")
    for n, row in enumerate(rows, start=2):
        row = row + [""] * (len(HEADERS) - len(row))
        current = row[col["Status"]]
        if current not in ("Sent", "Applied") or not row[col["Thread ID"]]:
            continue
        thread = gmail().users().threads().get(userId="me", id=row[col["Thread ID"]], format="metadata",
                                               metadataHeaders=["From"]).execute()
        senders = [h["value"].lower() for m in thread.get("messages", [])
                   for h in m["payload"].get("headers", []) if h["name"] == "From"]
        others = [s for s in senders if me not in s]
        status = current
        if any("mailer-daemon" in s or "postmaster" in s for s in others):
            status = "Bounced"
        elif others:
            status = "Replied"
        if status != current:
            found.append({"company": row[col["Company"]], "role": row[col["Role"]], "status": status,
                          "fp": row[col["Fingerprint"]]})
        updates.append({"range": f"'{config.SHEET_TAB}'!G{n}:I{n}",
                        "values": [[status, row[col["Thread ID"]], now]]})
    if updates and not config.DRY_RUN:
        sheets().values().batchUpdate(spreadsheetId=config.SHEET_ID, body={
            "valueInputOption": "RAW", "data": updates}).execute()
    return {"ok": True, "checked": len(updates), "changes": found}


# ---------------- tool 4: stage changes from the app ----------------
def update_rows(updates: list[dict]) -> dict:
    """Update Status / Notes of existing sheet rows, matched by Fingerprint.
    updates = [{"fp": "...", "Status": "Interview", "Notes": "..."}]"""
    if not updates:
        return {"ok": True, "updated": 0}
    if config.DRY_RUN:
        return {"ok": True, "dry_run": True, "updated": 0}
    if not config.SHEET_ID:
        return {"ok": False, "error": "No tracker sheet yet - create one in Settings → Google"}
    _ensure_tab()
    fps = sheets().values().get(spreadsheetId=config.SHEET_ID,
                                range=f"'{config.SHEET_TAB}'!K2:K").execute().get("values", [])
    row_of = {r[0]: n for n, r in enumerate(fps, start=2) if r}
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    data, missing = [], []
    for u in updates:
        n = row_of.get(u["fp"])
        if not n:
            missing.append(u["fp"])
            continue
        data.append({"range": f"'{config.SHEET_TAB}'!G{n}", "values": [[u.get("Status", "")]]})
        data.append({"range": f"'{config.SHEET_TAB}'!I{n}:J{n}", "values": [[now, u.get("Notes", "")]]})
    if data:
        sheets().values().batchUpdate(spreadsheetId=config.SHEET_ID,
                                      body={"valueInputOption": "RAW", "data": data}).execute()
    return {"ok": True, "updated": len(data) // 2, "not_in_sheet": missing}


# ---------------- tool 5: collect from Gmail ----------------
JOB_URL = re.compile(r"https?://(?:[a-z]+\.)?linkedin\.com/(?:comm/)?jobs/view/(\d+)[^\s>)\]]*", re.I)


def _body_text(payload: dict) -> str:
    """Prefer text/plain; fall back to HTML with tags stripped."""
    parts, stack = {"text/plain": [], "text/html": []}, [payload]
    while stack:
        p = stack.pop()
        stack.extend(p.get("parts", []))
        data = p.get("body", {}).get("data")
        if data and p.get("mimeType") in parts:
            parts[p["mimeType"]].append(base64.urlsafe_b64decode(data + "==").decode("utf-8", "ignore"))
    if parts["text/plain"]:
        return "\n".join(parts["text/plain"])
    h = "\n".join(parts["text/html"])
    h = re.sub(r"<(script|style)[\s\S]*?</\1>", " ", h, flags=re.I)
    h = re.sub(r'<a [^>]*href="([^"]+)"[^>]*>', r" \1 ", h, flags=re.I)
    h = re.sub(r"<br\s*/?>|</(p|div|tr|li|h\d)>", "\n", h, flags=re.I)
    return html.unescape(re.sub(r"<[^>]+>", " ", h))


def split_email_into_posts(text: str, received: str) -> list[str]:
    """LinkedIn job-alert email -> one item per job. Anything else (friend's forward) -> split on '---'."""
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
    lines = [ln for ln in lines if ln]
    jobs, seen, buffer = [], set(), []
    for ln in lines:
        m = JOB_URL.search(ln)
        if not m:
            buffer.append(ln)
            continue
        if m.group(1) not in seen:
            seen.add(m.group(1))
            heading = [b for b in buffer[-6:] if not re.match(r"^(view job|apply|-{3,}|={3,})", b, re.I)]
            jobs.append(f"[LinkedIn job alert, received {received}]\n" + "\n".join(heading[-4:])
                        + f"\nApply link: https://www.linkedin.com/jobs/view/{m.group(1)}")
        buffer = []
    if jobs:
        return jobs
    return [p.strip() for p in re.split(r"^\s*-{3,}\s*$", text, flags=re.M) if len(p.strip()) > 40]


def fetch_gmail_posts(max_per_label: int = 25) -> dict:
    """Pull UNREAD mails under GMAIL_LABELS, queue each job, then mark the mails read."""
    labels = {lb["name"].lower(): lb["id"] for lb in gmail().users().labels().list(userId="me").execute()["labels"]}
    added = dupes = mails = 0
    missing = [n for n in config.GMAIL_LABELS if n.lower() not in labels]
    for name in config.GMAIL_LABELS:
        if name.lower() not in labels:
            continue
        res = gmail().users().messages().list(userId="me", labelIds=[labels[name.lower()], "UNREAD"],
                                              maxResults=max_per_label).execute()
        for ref in res.get("messages", []):
            msg = gmail().users().messages().get(userId="me", id=ref["id"], format="full").execute()
            received = datetime.fromtimestamp(int(msg["internalDate"]) / 1000).date().isoformat()
            for post in split_email_into_posts(_body_text(msg["payload"]), received):
                if store.add_item(post, source=f"gmail:{name}", received=received):
                    added += 1
                else:
                    dupes += 1
            gmail().users().messages().modify(userId="me", id=ref["id"],
                                              body={"removeLabelIds": ["UNREAD"]}).execute()
            mails += 1
    return {"ok": True, "emails_read": mails, "queued": added, "duplicates": dupes, "missing_labels": missing}


if __name__ == "__main__":
    if sys.argv[1:] == ["auth"]:
        print(f"Signed in as {auth()}. Use the SEPARATE agent Gmail.")
    else:
        print("Usage: python tools.py auth")
