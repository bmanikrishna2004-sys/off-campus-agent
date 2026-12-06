# Placement Agent v2

An AI agent for off-campus PM / AI PM / agentic product role hunting. It collects posts, keeps only fresh full-time PM roles, finds the apply email, drafts a tailored email with the right CV, **waits for your approval**, sends it from your agent Gmail, logs it to Google Sheets and checks for replies.

Built with **LangGraph** (agent), **MCP** (Gmail + Sheets tools), **LangSmith** (tracing) and **Streamlit** (UI).

## What changed from v1

| Problem | v2 fix |
|---|---|
| Fiddly code edits | Roles live only in `profile.yaml`. You'll never need to edit code to add a role. |
| Pasting every post by hand | 3 ways to collect: **Ctrl+C clipboard mode**, **Gmail labels** (LinkedIn alerts + friend's forwards), or bulk paste |
| Slow on 8 GB RAM | Free **Groq** cloud model by default (about 1-3 s/post, 4 posts in parallel). Ollama is optional |
| Hard to debug | `python doctor.py` checks every part and tells you the fix |
| Work lost on refresh | Everything is saved in a local queue (`data/state.db`) |
| MCP 2.x broke `FastMCP` | Works with both mcp 1.x and 2.x |

---

## Setup (once, about 20 min, all inside the app)

### 1. Install
Unzip, open the folder in VS Code, and in the terminal (Ctrl+`):
```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
streamlit run app.py
```
The app opens in your browser. You don't need to create or edit `.env` or `profile.yaml` by hand.

### 2. Open ⚙️ Settings (left sidebar) and go through the tabs
The checklist at the top turns ✅ as you go.

| Tab | What to do |
|---|---|
| 🤖 **AI model** | Click **Get a free key**, paste your Groq key, **Save**, then **Test model** |
| 👤 **Profile** | Name, degree, phone, LinkedIn, a 1-2 line summary, skills, projects → **Save** |
| 📄 **Roles & CVs** | One row per role type (default, ai_pm, agentic, fintech...) with its CV and cover-letter links. Add a row to add a role → **Save** |
| 🔗 **Google** | **1:** follow the 5 steps and upload `credentials.json` (you can reuse the one from v1). **2:** **Sign in with Google**, using the separate agent Gmail. **3:** **Create a new tracker sheet for me**. **4 (optional):** create the Gmail labels and add the 2 filters shown |
| 📏 **Rules** | Max post age, daily email limit, follow-up days |
| 📊 **LangSmith & MCP** | Turn tracing on, paste your key, **Save**, **Test** |
| 🩺 **Health check** | **Run health check** until there are no ❌ |

### 3. Go live
Back on the Dashboard, flip **Live mode: really send emails** in the sidebar. It stays locked until the required setup is done. Keep the daily limit at 10 for the first week with a new Gmail.

Privacy: with Groq or Gemini, post text and your profile summary are sent to that provider. Keys are stored only in `.env` on your laptop. `.gitignore` keeps `.env`, `credentials.json` and `token.json` out of GitHub.

---

## Daily routine (10-15 min, one screen)

```bash
.venv\Scripts\activate
streamlit run app.py
```

```
┌ Sidebar ────────────┐ ┌ Today · KPIs: To approve | Need email | Forms | Applied | Responses | Due ┐
│ Paste posts → Add   │ │ 👉 Next: tells you the one thing to do now        [🚀 Run daily check] │
│ 📥 Gmail  ⚡ Analyze │ │ ✉️ Apply | 📋 Tracker | 🔔 Follow-ups | 📈 Insights | 🗂️ All posts      │
│ Emails today 3/10   │ │                                                                      │
│ ⚙️ System, links    │ │   post on the left  ·  editable email on the right  ·  ◀ 1 of 5 ▶    │
└─────────────────────┘ └──────────────────────────────────────────────────────────────────────┘
```

1. **Collect.** Click **🚀 Run daily check**: it fetches Gmail alerts, analyzes everything and checks replies. Add more posts from the sidebar (Analyze right away is on by default), or keep `python clip_collector.py` running and press Ctrl+C on posts.
2. **✉️ Apply.** Work through one card at a time:
   - **Drafts:** read the post on the left, edit the email on the right, then **Approve & send**. The next draft appears automatically. Nothing is sent without this click.
   - **Need email:** paste the email you found, then **Draft email**, which takes you to Drafts. Or **Open apply link** → **I applied via form**, or **Save form for later**.
   - **Forms to fill:** your saved forms. Open each, apply, then click **✅ Applied**.
3. **📋 Tracker.** Every application in one table. Change **Stage** (Applied → Replied → Interview → Offer / Rejected / Ghosted), add **Notes** and a **Next step** date, then **Save changes**. The Google Sheet updates too. **Check replies** marks Replied or Bounced automatically. **CSV** downloads everything.
4. **🔔 Follow-ups.** Emails with no reply after `FOLLOWUP_DAYS` (default 7) get a ready-made follow-up, sent as a reply in the same thread. You can also snooze it or mark it ghosted. Your Next step reminders show up here on their date.
5. **📈 Insights.** Funnel (collected → relevant → applied → responded → interview → offer), applications per day, by role, where your posts come from, and why posts were skipped.
6. **🗂️ All posts.** Click any post to read it in full, re-analyze it or dismiss it.

**Practice vs live:** the app starts in practice mode (nothing is sent or written to the sheet). Flip **Live mode** in the sidebar when drafts look right. Follow-ups count toward the daily limit. Anything you track in practice mode stays local: click **⬆️ Sync to sheet** in the Tracker once you're live.

---

## Troubleshooting

Run **Settings → 🩺 Health check** (or `python doctor.py`) first. Common issues:

| Symptom | Fix |
|---|---|
| `model ... decommissioned / not found` | Model was retired. Change **Model** in Settings → AI model (see console.groq.com/docs/models) |
| `Google sign-in is from an older version` | Settings → Google → **Switch account** and sign in again |
| `access_denied` in Google sign-in | Add the agent Gmail as a **Test user** on the OAuth consent screen |
| `Rate limit` (429) | Settings → AI model → Advanced → lower *Posts analysed in parallel* |
| MCP errors | Settings → LangSmith & MCP → turn MCP off. The same tools are then called directly |
| Gmail fetch says `Labels not found` | Settings → Google → step 4 → **Save & create labels** |
| Analyze shows `failed` | Usually network or key problems. Fix it and click Analyze again: failed posts are retried |
| Clipboard collector sees nothing | Run it in its own terminal, inside the `.venv` |
| Start over with an empty queue | Stop the app and delete `data/state.db` |

---

## Files

| File | Role |
|---|---|
| `app.py` | Entry point (page navigation) |
| `views/dashboard.py` | Collect, apply, track, follow up, insights |
| `views/settings.py` | All setup: model, profile, roles, Google, rules, LangSmith, health check |
| `setup_status.py` | Setup checklist |
| `.streamlit/config.toml` | UI theme |
| `agent.py` | LangGraph graph: prefilter → extract → find_emails → screen → draft |
| `tools.py` | Gmail and Sheets functions + `python tools.py auth` |
| `mcp_server.py` | Exposes those functions as MCP tools |
| `mcp_client.py` | How the app calls the tools (via MCP, or directly) |
| `store.py` | SQLite queue + duplicate detection |
| `config.py` | Settings, role → CV picking, LLM choice |
| `clip_collector.py` | Ctrl+C collector |
| `doctor.py` | Health check |
| `profile.yaml` / `.env` | Your details / your keys and switches. Written by the Settings page |

---

## Interview cheat sheet

**30-second pitch:** "I built a human-in-the-loop job application agent. A LangGraph state graph screens each post, extracts structured fields with an LLM, finds the apply email with a regex so it can't be hallucinated, picks the right CV by role, and drafts an email. Nothing is sent until I approve. Gmail and Sheets are exposed as MCP tools, and every run is traced in LangSmith."

**Graph:**
```
START ─┬─> prefilter ─(no PM words)───────────────────────────> END   (no LLM cost)
       │      └─> extract (LLM, JSON) -> find_emails (regex) -> screen ─(skip / no email)─> END
       │                                                         └─> draft (LLM) -> END
       └─(resume: user supplied email)─────────────────────────────> draft
```

**Design decisions you can defend:**
1. **Deterministic where possible, LLM where needed.** Keyword prefilter, regex email extraction, rule-based screening (age, full-time). The LLM only reads messy text and writes prose. This makes the agent cheaper, faster and hard to fool into inventing an email.
2. **Human-in-the-loop.** Sending is irreversible and affects reputation, so it needs explicit approval. Guardrails: dry run, daily cap, email validation, warnings (missing company name, placeholders, unclear post date).
3. **Resumable graph.** A conditional edge from START lets a post that stopped at "no email" resume straight at `draft` once I supply the address, without re-running extraction.
4. **MCP.** Tools live in a separate server process with a standard protocol. The same `send_email` tool could be used by Claude Desktop or another agent, and the agent doesn't know Gmail API details. Trade-off: process overhead, so there's a direct-call switch.
5. **Observability.** LangSmith traces each node with tags (source, provider) and metadata (post fingerprint), so I can open any bad draft and see the exact prompt and output that produced it.
6. **Throughput.** Parallel analysis (thread pool, configurable for rate limits), duplicate fingerprinting, and a persistent queue so nothing is processed twice.
7. **Grounding the draft.** The model gets only facts from my profile, is told not to invent anything, and links and signature are appended in code, not generated.

**What I'd add next:** a LangSmith evaluation dataset of labelled posts (accuracy of skip/keep and email extraction), LLM-as-judge scoring of drafts, and follow-up reminders after 7 days with no reply.

**Ethics:** no LinkedIn scraping (against its terms). Only emails published in the post or found manually are used, every email is approved by a human, and sends are capped daily.
