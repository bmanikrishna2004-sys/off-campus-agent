"""Settings page: everything you used to edit in .env / profile.yaml, plus Google setup and health checks."""
import json
import re
import time

import pandas as pd
import streamlit as st

import config
import setup_status
import tools

st.markdown("## ⚙️ Settings")
st.caption("Changes are saved to `.env` and `profile.yaml` in your project folder and apply immediately.")

for msg, icon in st.session_state.pop("toasts", []):
    st.toast(msg, icon=icon)


def saved(msg: str = "Saved"):
    for k in config.SECRET_KEYS:  # never keep typed keys around in the browser session
        st.session_state.pop(f"in_{k}", None)
    st.session_state.setdefault("toasts", []).append((msg, "✅"))
    st.rerun()


def secret_input(label: str, key: str, help_text: str = "") -> str:
    """Password box that never shows the stored key. Blank = keep the saved one."""
    has = bool(config.env(key))
    return st.text_input(label, type="password", key=f"in_{key}",
                         placeholder="•••••••• saved - type to replace" if has else "paste key here",
                         help=help_text or "Stored only in .env on your laptop.")


# ---------------- checklist ----------------
steps = setup_status.steps()
cols = st.columns(len(steps))
for c, s in zip(cols, steps):
    c.markdown(f"{'✅' if s['done'] else ('⬜' if s['required'] else '◽')} **{s['label']}**"
               + ("" if s["required"] else " *(optional)*"))
    c.caption(s["hint"] if not s["done"] or s["key"] == "google" else "Done")

tabs = st.tabs(["🤖 AI model", "👤 Profile", "📄 Roles & CVs", "🔗 Google", "📏 Rules", "📊 LangSmith & MCP",
                "🩺 Health check"])

# ======================= AI model =======================
with tabs[0]:
    providers = {"groq": "Groq (free, fastest - recommended)", "gemini": "Google Gemini (free tier)",
                 "ollama": "Ollama (local, private, slow on 8 GB RAM)"}
    provider = st.radio("Provider", list(providers), format_func=providers.get, horizontal=True,
                        index=list(providers).index(config.LLM_PROVIDER) if config.LLM_PROVIDER in providers else 0)
    upd = {"LLM_PROVIDER": provider}
    if provider == "groq":
        c1, c2 = st.columns([2, 1], vertical_alignment="bottom")
        with c1:
            k = secret_input("Groq API key", "GROQ_API_KEY")
        c2.link_button("Get a free key ↗", "https://console.groq.com/keys")
        upd["GROQ_MODEL"] = st.text_input("Model", config.env("GROQ_MODEL", "openai/gpt-oss-120b"),
                                          help="If a test says 'model not found', pick a current one at "
                                               "console.groq.com/docs/models")
        if k:
            upd["GROQ_API_KEY"] = k
    elif provider == "gemini":
        c1, c2 = st.columns([2, 1], vertical_alignment="bottom")
        with c1:
            k = secret_input("Gemini API key", "GOOGLE_API_KEY")
        c2.link_button("Get a free key ↗", "https://aistudio.google.com/apikey")
        upd["GEMINI_MODEL"] = st.text_input("Model", config.env("GEMINI_MODEL", "gemini-flash-latest"))
        if k:
            upd["GOOGLE_API_KEY"] = k
        st.caption("Note: on Gemini's free tier Google may use prompts to improve its products.")
    else:
        upd["OLLAMA_MODEL"] = st.text_input("Ollama model", config.env("OLLAMA_MODEL", "qwen2.5:3b"),
                                            help="Run `ollama pull <model>` first. qwen2.5:3b suits 8 GB RAM.")
    with st.expander("Advanced"):
        if provider != "ollama":
            upd["FALLBACK_TO_OLLAMA"] = str(st.toggle("If the cloud model fails, retry on local Ollama",
                                                      config.env_bool("FALLBACK_TO_OLLAMA", False))).lower()
        conc = st.slider("Posts analysed in parallel", 1, 8,
                         max(1, min(8, config.LLM_CONCURRENCY)), help="Lower it if you see rate-limit (429) errors.")
        upd["LLM_CONCURRENCY"] = str(conc)

    b1, b2 = st.columns([1, 5])
    if b1.button("💾 Save", type="primary", key="save_llm"):
        config.save_env(upd)
        saved("AI model saved")
    if b2.button("🧪 Test model", key="test_llm"):
        from agent import ask_llm
        t = time.time()
        try:
            out = ask_llm('Return ONLY this JSON: {"ok": true}')
            if out.get("ok"):
                st.success(f"Works: {config.llm_label()} answered in {time.time() - t:.1f}s")
            else:
                st.warning(f"Unexpected reply: {out}")
        except Exception as e:
            msg = str(e)
            hint = ("Model name retired or wrong - change Model." if re.search(r"decommission|not found|404", msg, re.I)
                    else "Key rejected - paste it again and Save." if re.search(r"401|api.?key|auth", msg, re.I)
                    else "Check your internet connection." if re.search(r"connect|timeout", msg, re.I) else "")
            st.error(f"{hint} ({type(e).__name__}: {msg[:200]})")
    st.caption("Save first, then test. Test uses the saved settings.")

# ======================= Profile =======================
with tabs[1]:
    p = dict(config.load_profile())
    v = lambda key: config.clean(p.get(key)) or ""  # noqa: E731 - hide EDIT-ME placeholders
    with st.form("profile"):
        c1, c2 = st.columns(2)
        name = c1.text_input("Full name *", v("name"))
        college = c2.text_input("College", v("college") or "IIT Kharagpur")
        degree = c1.text_input("Degree & year", v("degree"), placeholder="B.Tech in ..., 2026")
        phone = c2.text_input("Phone", v("phone"))
        linkedin = c1.text_input("LinkedIn URL", v("linkedin"))
        github = c2.text_input("GitHub / portfolio", v("github"))
        summary = st.text_area("Summary * (1-2 lines - the AI uses this to pitch you)", v("summary"), height=90)
        skills = st.text_area("Skills (one per line)", "\n".join(x for x in (p.get("skills") or []) if config.clean(x)),
                              height=110)
        st.markdown("**Projects** - the AI mentions the ones matching the job's role. "
                    "Add a row with the ＋ at the bottom of the table.")
        roles = list((p.get("roles") or {}).keys())
        proj = pd.DataFrame([{"Project": pr.get("name", ""), "One line (with a result)": pr.get("line", ""),
                              "Relevant roles": ", ".join(pr.get("focus") or [])}
                             for pr in (p.get("projects") or []) if config.clean(pr.get("line"))]
                            or [{"Project": "", "One line (with a result)": "", "Relevant roles": ""}])
        proj = st.data_editor(proj, num_rows="dynamic", hide_index=True, key="proj_editor",
                              column_config={"Relevant roles": st.column_config.TextColumn(
                                  help=f"Comma-separated role keys: {', '.join(roles)}")})
        if st.form_submit_button("💾 Save profile", type="primary"):
            projects = []
            for _, r in proj.iterrows():
                if str(r["Project"] or "").strip() and str(r["One line (with a result)"] or "").strip():
                    projects.append({"name": str(r["Project"]).strip(), "line": str(r["One line (with a result)"]).strip(),
                                     "focus": [x.strip() for x in str(r["Relevant roles"] or "").split(",") if x.strip()]})
            p.update({"name": name.strip(), "college": college.strip(), "degree": degree.strip(),
                      "phone": phone.strip(), "linkedin": linkedin.strip(), "github": github.strip(),
                      "summary": summary.strip(),
                      "skills": [x.strip() for x in skills.splitlines() if x.strip()], "projects": projects})
            p.pop("email", None)  # the sending address comes from the connected Gmail
            config.save_profile(p)
            saved("Profile saved")

# ======================= Roles & CVs =======================
with tabs[2]:
    st.markdown("One row per kind of role. The AI reads each **description** to pick the best match for a job, "
                "then attaches that row's CV (and cover letter, only if the post asks for one). "
                "Empty links fall back to **default**. Add a role with the ＋ at the bottom.")
    p = dict(config.load_profile())
    roles_df = pd.DataFrame([{"Key": k, "Description": (r or {}).get("description", ""),
                              "CV link": config.clean((r or {}).get("cv")) or "",
                              "Cover letter link": config.clean((r or {}).get("cover_letter")) or ""}
                             for k, r in (p.get("roles") or {"default": {}}).items()])
    url = r"^(https?://.+)?$"
    edited = st.data_editor(roles_df, num_rows="dynamic", hide_index=True, key="roles_editor",
                            column_config={
                                "Key": st.column_config.TextColumn(help="short_name, e.g. healthtech", required=True,
                                                                   validate=r"^[a-z][a-z0-9_]*$", width="small"),
                                "Description": st.column_config.TextColumn(width="large"),
                                "CV link": st.column_config.TextColumn(validate=url),
                                "Cover letter link": st.column_config.TextColumn(validate=url)})
    st.caption("Tip: in Google Drive, set each file to *Anyone with the link → Viewer* before pasting its link.")
    if st.button("💾 Save roles", type="primary"):
        rows = [r for _, r in edited.iterrows() if str(r["Key"] or "").strip()]
        keys = [str(r["Key"]).strip().lower() for r in rows]
        if "default" not in keys:
            st.error("Keep a role with key `default` - it is the fallback.")
        elif len(set(keys)) != len(keys):
            st.error("Each key must be unique.")
        elif not all(re.fullmatch(r"[a-z][a-z0-9_]*", k) for k in keys):
            st.error("Keys: lowercase letters, digits and _ only (e.g. ai_pm).")
        else:
            new = {}
            for k, r in zip(keys, rows):
                entry = {"description": str(r["Description"] or k).strip()}
                for col, field in (("CV link", "cv"), ("Cover letter link", "cover_letter")):
                    if str(r[col] or "").strip():
                        entry[field] = str(r[col]).strip()
                new[k] = entry
            p["roles"] = dict(sorted(new.items(), key=lambda kv: kv[0] != "default"))
            config.save_profile(p)
            saved(f"Saved {len(new)} role(s)")

# ======================= Google =======================
with tabs[3]:
    st.markdown("Use your **separate agent Gmail** for every step here.")

    # Step 1: credentials.json
    with st.container(border=True):
        has_creds = tools.CREDS_FILE.exists()
        st.markdown(f"**1 · Google app credentials** {'✅' if has_creds else '⬜'}")
        with st.expander("How to get credentials.json (one time, ~5 min)", expanded=not has_creds):
            st.markdown(
                "1. Open Google Cloud Console and create a project (any name).\n"
                "2. Enable **Gmail API** and **Google Sheets API** (buttons below).\n"
                "3. **OAuth consent screen** → External → fill the app name → add your agent Gmail under **Test users**.\n"
                "4. **Credentials → Create credentials → OAuth client ID → Desktop app** → **Download JSON**.\n"
                "5. Upload that file here.")
            l1, l2, l3, l4 = st.columns(4)
            l1.link_button("Cloud Console ↗", "https://console.cloud.google.com/projectcreate")
            l2.link_button("Enable Gmail API ↗", "https://console.cloud.google.com/apis/library/gmail.googleapis.com")
            l3.link_button("Enable Sheets API ↗", "https://console.cloud.google.com/apis/library/sheets.googleapis.com")
            l4.link_button("Credentials ↗", "https://console.cloud.google.com/apis/credentials")
        up = st.file_uploader("Upload credentials.json" if not has_creds else "Replace credentials.json", type="json")
        if up is not None and st.session_state.get("creds_uploaded") != up.file_id:
            try:
                data = json.loads(up.getvalue())
                if not ({"installed", "web"} & set(data)):
                    raise ValueError("this isn't an OAuth client file (expected an 'installed' section)")
                tools.CREDS_FILE.write_bytes(up.getvalue())
                st.session_state["creds_uploaded"] = up.file_id
                saved("credentials.json saved")
            except Exception as e:
                st.error(f"Not saved: {e}")

    # Step 2: sign in
    with st.container(border=True):
        account = setup_status.google_account()
        st.markdown(f"**2 · Sign in** {'✅ connected as **' + account + '**' if account else '⬜'}")
        if tools.TOKEN_FILE.exists() and not account:
            st.warning("Saved sign-in is expired or from an older version - sign in again.")
        c1, c2 = st.columns([1, 4])
        if c1.button("🔐 Sign in with Google" if not account else "🔁 Switch account", disabled=not has_creds,
                     type="primary" if not account else "secondary"):
            with st.spinner("A browser tab opened - sign in with the agent Gmail and allow access (5 min max)..."):
                try:
                    tools.TOKEN_FILE.unlink(missing_ok=True)
                    tools.reset_google()
                    who = tools.auth()
                    setup_status.forget_google()
                    saved(f"Connected as {who}")
                except Exception as e:
                    st.error(f"Sign-in failed: {e}. If Google says 'access blocked', add this Gmail as a "
                             "Test user on the OAuth consent screen.")
        if account and c2.button("Disconnect"):
            tools.TOKEN_FILE.unlink(missing_ok=True)
            tools.reset_google()
            setup_status.forget_google()
            saved("Disconnected")

    # Step 3: tracker sheet
    with st.container(border=True):
        st.markdown(f"**3 · Tracker sheet** {'✅' if config.SHEET_ID else '⬜'}")
        if config.SHEET_ID:
            st.link_button("Open tracker sheet ↗", f"https://docs.google.com/spreadsheets/d/{config.SHEET_ID}")
        c1, c2 = st.columns(2)
        if c1.button("➕ Create a new tracker sheet for me", disabled=not account):
            try:
                sid = tools.create_tracker_sheet()
                config.save_env({"SHEET_ID": sid})
                saved("Tracker sheet created in your agent Gmail's Drive")
            except Exception as e:
                st.error(f"Could not create: {e}")
        with c2.popover("…or use an existing sheet"):
            link = st.text_input("Paste the sheet's URL or ID")
            tab = st.text_input("Tab name", config.SHEET_TAB)
            if st.button("Use this sheet"):
                m = re.search(r"/d/([A-Za-z0-9_-]{20,})", link)
                sid = m.group(1) if m else link.strip()
                if not re.fullmatch(r"[A-Za-z0-9_-]{20,}", sid):
                    st.error("That doesn't look like a Google Sheet link.")
                else:
                    config.save_env({"SHEET_ID": sid, "SHEET_TAB": tab})
                    saved("Sheet saved")

    # Step 4: labels for automatic collection
    with st.container(border=True):
        st.markdown("**4 · Gmail labels for job alerts** *(optional - powers the 📥 Gmail button)*")
        labels = st.text_input("Labels to read", ", ".join(config.GMAIL_LABELS))
        c1, c2 = st.columns([1, 3])
        if c1.button("💾 Save & create labels", disabled=not account):
            config.save_env({"GMAIL_LABELS": ",".join(x.strip() for x in labels.split(",") if x.strip())})
            try:
                made = tools.ensure_gmail_labels()
                saved(f"Created: {', '.join(made)}" if made else "Labels already exist")
            except Exception as e:
                st.error(f"Could not create labels: {e}")
        first, second = (config.GMAIL_LABELS + ["job-alerts", "job-leads"])[:2]
        with st.expander("Then add 2 Gmail filters (Gmail doesn't let apps do this part)"):
            st.markdown(f"In the **agent Gmail** → search bar → *Show search options*, paste the query, "
                        f"→ *Create filter* → *Apply the label*:")
            st.code("from:jobalerts-noreply@linkedin.com", language=None)
            st.caption(f"→ label **{first}**")
            st.code("from:(your-friend@gmail.com OR your-main@gmail.com)", language=None)
            st.caption(f"→ label **{second}**")
            st.markdown("In your **main Gmail**: *Settings → Forwarding* → add the agent Gmail, then a filter "
                        "`from:jobalerts-noreply@linkedin.com` → *Forward it to* the agent Gmail. "
                        "On LinkedIn, set job alerts for AI PM / APM / PM to **Daily**.")
            st.link_button("Open Gmail filter settings ↗", "https://mail.google.com/mail/u/0/#settings/filters")

# ======================= Rules =======================
with tabs[4]:
    with st.form("rules"):
        c1, c2, c3 = st.columns(3)
        age = c1.number_input("Max post age (days)", 0, 30, config.MAX_POST_AGE_DAYS,
                              help="Older posts are skipped automatically")
        cap = c2.number_input("Daily email limit", 1, 50, config.DAILY_SEND_CAP,
                              help="Keep ≤10/day for the first week with a new Gmail")
        fu = c3.number_input("Follow up after (days)", 2, 30, config.FOLLOWUP_DAYS)
        practice = st.toggle("🧪 Practice mode - don't send emails or write the sheet", config.DRY_RUN)
        if st.form_submit_button("💾 Save rules", type="primary"):
            if not practice and not setup_status.ready_for_live():
                st.error("Finish the required setup steps (top of this page) before turning practice mode off.")
            else:
                config.save_env({"MAX_POST_AGE_DAYS": age, "DAILY_SEND_CAP": cap, "FOLLOWUP_DAYS": fu,
                                 "DRY_RUN": str(practice).lower()})
                saved("Rules saved")

# ======================= LangSmith & MCP =======================
with tabs[5]:
    st.markdown("**LangSmith** records every agent step (prompts, outputs, timings) so you can debug a bad "
                "draft, and show the trace in interviews.")
    tracing = st.toggle("Record traces in LangSmith", config.env_bool("LANGSMITH_TRACING", False))
    c1, c2 = st.columns([2, 1], vertical_alignment="bottom")
    with c1:
        lk = secret_input("LangSmith API key", "LANGSMITH_API_KEY")
    c2.link_button("Get a key ↗", "https://smith.langchain.com/settings")
    project = st.text_input("Project name", config.env("LANGSMITH_PROJECT", "placement-agent"))
    st.divider()
    use_mcp = st.toggle("Call Gmail/Sheets tools through the MCP server", config.USE_MCP,
                        help="On: the app talks to mcp_server.py over MCP (the architecture you explain in "
                             "interviews). Off: same functions called directly - use if MCP gives trouble.")
    b1, b2 = st.columns([1, 5])
    if b1.button("💾 Save", type="primary", key="save_ls"):
        upd = {"LANGSMITH_TRACING": str(tracing).lower(), "LANGSMITH_PROJECT": project, "USE_MCP": str(use_mcp).lower()}
        if lk:
            upd["LANGSMITH_API_KEY"] = lk
        config.save_env(upd)
        saved("Saved")
    if b2.button("🧪 Test LangSmith"):
        try:
            from langsmith import Client
            next(iter(Client().list_projects(limit=1)), None)
            st.success("LangSmith key works.")
        except Exception as e:
            st.error(f"{type(e).__name__}: {str(e)[:200]}")

# ======================= Health check =======================
with tabs[6]:
    st.markdown("Runs every check (model, profile, Google, sheet, LangSmith, MCP) and tells you what to fix.")
    if st.button("🩺 Run health check", type="primary"):
        import doctor
        icons = {"ok": "✅", "warn": "⚠️", "bad": "❌"}
        bad = 0
        with st.status("Checking...", expanded=True) as box:
            for name, level, msg in doctor.run_checks():
                bad += level == "bad"
                st.markdown(f"{icons[level]} **{name}**" + (f" - {msg}" if msg else ""))
            box.update(label="All good" if not bad else f"{bad} problem(s) - fix the ❌ lines top to bottom",
                       state="complete" if not bad else "error", expanded=True)
