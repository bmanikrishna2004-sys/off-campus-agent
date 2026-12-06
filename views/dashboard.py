"""Dashboard page: collect posts, apply, follow up and track everything on one screen."""
import re
from datetime import date, datetime, timedelta

import altair as alt
import pandas as pd
import streamlit as st

import agent
import config
import setup_status
import store
from mcp_client import call_tool


STAGES = ["To apply", "Applied", "Replied", "Interview", "Offer", "Rejected", "Ghosted", "Bounced", "Withdrawn"]
RESPONDED = {"Replied", "Interview", "Offer", "Rejected"}
FOLLOWUP_DAYS = config.FOLLOWUP_DAYS
TODAY = date.today()


# ======================= helpers =======================
def tool(name: str, **args) -> dict:
    try:
        return call_tool(name, **args)
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def notify(msg: str, icon: str = "✅"):
    st.session_state.setdefault("toasts", []).append((msg, icon))


def info(item: dict) -> dict:
    return item["data"].get("info") or {}


def stage_of(item: dict) -> str:
    return item["data"].get("stage") or ("Applied" if item["status"] == "sent" else "To apply")


def get(fp: str) -> dict:
    return next(i for i in store.get_items() if i["fp"] == fp)


def applications() -> list[dict]:
    return [i for i in store.get_items("sent", "form")]


def applied_on(item: dict) -> str:
    return (item.get("sent_at") or item["data"].get("applied_at") or item["updated_at"] or "")[:10]


def signature() -> str:
    p = config.load_profile()
    return "\n".join(x for x in (config.clean(p.get(k)) for k in ("name", "degree", "phone", "linkedin")) if x)


def sheet_row(item: dict) -> dict:
    d, i = item["data"], info(item)
    return {"Company": i.get("company"), "Role": i.get("role"), "Focus": d.get("focus") or i.get("role_focus"),
            "Method": d.get("method", "-"), "To / Link": d.get("to") or i.get("apply_link") or "",
            "Status": d.get("stage") or "Skipped", "Thread ID": d.get("thread_id", ""),
            "Notes": d.get("notes") or d.get("reason") or "", "Fingerprint": item["fp"]}


def save_application(fp: str, status: str, stage: str, method: str, **extra):
    """Record an application locally (always), then on the sheet (unless dry run)."""
    store.update(fp, status, stage=stage, method=method, applied_at=TODAY.isoformat(), **extra)
    res = tool("log_rows", rows=[sheet_row(get(fp))])
    if res.get("ok") and not res.get("dry_run"):
        store.update(fp, logged=True)
    elif not res.get("ok"):
        notify(f"Saved locally, sheet failed: {res.get('error')}. Use 'Sync to sheet' later.", "⚠️")


def set_stage(changes: list[dict]):
    """changes = [{"fp", "stage", "notes", "next_step"}] -> local store + sheet rows."""
    to_sheet = []
    for c in changes:
        store.update(c["fp"], stage=c["stage"], notes=c.get("notes", ""), next_step=c.get("next_step") or "")
        if get(c["fp"])["data"].get("logged"):
            to_sheet.append({"fp": c["fp"], "Status": c["stage"], "Notes": c.get("notes", "")})
    if to_sheet:
        res = tool("update_rows", updates=to_sheet)
        if not res.get("ok"):
            notify(f"Sheet update failed: {res.get('error')}", "⚠️")


def analyze(where):
    """Run the agent on the queue, log skipped posts to the sheet, report."""
    with where:
        bar = st.progress(0.0, text="Analyzing posts...")
        tally = agent.analyze_queue(lambda d, n: bar.progress(d / n, text=f"Analyzed {d}/{n}"))
        bar.empty()
    skips = [i for i in store.get_items("skipped") if not i["data"].get("logged")]
    if skips:
        res = tool("log_rows", rows=[sheet_row(i) for i in skips])
        if res.get("ok") and not res.get("dry_run"):
            for i in skips:
                store.update(i["fp"], logged=True)
    if tally:
        notify("Analyzed: " + ", ".join(f"{v} {k.replace('_', ' ')}" for k, v in tally.items()))


def fetch_gmail():
    res = tool("fetch_gmail_posts")
    if res.get("ok"):
        notify(f"Gmail: {res['emails_read']} mail(s) → {res['queued']} new post(s)"
               + (f". Missing labels: {', '.join(res['missing_labels'])}" if res.get("missing_labels") else ""), "📥")
    else:
        notify(f"Gmail fetch failed: {res.get('error')}", "⚠️")


def check_replies():
    res = tool("check_replies")
    if not res.get("ok"):
        notify(f"Reply check failed: {res.get('error')}", "⚠️")
        return
    changed = [c for c in res.get("changes", []) if c.get("fp")]
    for c in changed:
        store.update(c["fp"], stage=c["status"])
    notify(f"Checked {res['checked']} thread(s): " +
           (", ".join(f"{c['company']} → {c['status']}" for c in changed) or "no new replies"), "📬")


def header(item: dict):
    i, d = info(item), item["data"]
    st.markdown(f"#### {i.get('company') or 'Unknown company'}")
    st.markdown(f"**{i.get('role') or 'Unknown role'}**")
    chips = [i.get("location"), f"role: {d.get('focus') or i.get('role_focus') or 'default'}",
             f"via {item['source']}",
             f"posted {i['posted_days_ago']}d ago" if i.get("posted_days_ago") is not None else None,
             f"{i['min_experience_years']}+ yrs" if i.get("min_experience_years") else None]
    st.markdown("".join(f"<span class='chip'>{c}</span>" for c in chips if c), unsafe_allow_html=True)
    for w in (d.get("warnings") or []) + (d.get("draft_warnings") or []):
        st.warning(w, icon="⚠️")
    with st.container(height=260, border=True):
        st.text(item["text"])


def pager(key: str, n: int) -> int:
    idx = min(st.session_state.get(key, 0), n - 1)
    a, b, c = st.columns([1, 3, 1])
    if a.button("◀ Prev", key=f"{key}_p", disabled=idx == 0):
        idx -= 1
    if c.button("Next ▶", key=f"{key}_n", disabled=idx >= n - 1):
        idx += 1
    st.session_state[key] = idx
    b.markdown(f"<div style='text-align:center;padding-top:.4rem'>{idx + 1} of {n}</div>", unsafe_allow_html=True)
    return idx


def bar(df: pd.DataFrame, cat: str, val: str, order=None, horizontal: bool = False):
    """Single-series bar chart: one hue, rounded data-end, recessive axes, hover tooltip."""
    c = alt.Axis(title=None, labelAngle=0, ticks=False, domain=False)
    v = alt.Axis(title=None, tickMinStep=1, grid=True, gridOpacity=0.25, domain=False, ticks=False)
    enc_cat = alt.X(f"{cat}:N", sort=order or "-y", axis=c) if not horizontal else \
        alt.Y(f"{cat}:N", sort=order or "-x", axis=c)
    enc_val = alt.Y(f"{val}:Q", axis=v) if not horizontal else alt.X(f"{val}:Q", axis=v)
    corners = ({"cornerRadiusTopRight": 4, "cornerRadiusBottomRight": 4} if horizontal
               else {"cornerRadiusTopLeft": 4, "cornerRadiusTopRight": 4})
    return (alt.Chart(df).mark_bar(color="#4F46E5", size=14, **corners)
            .encode(enc_cat, enc_val, tooltip=[cat, val]).properties(height=240, width="container"))


# ======================= data for this run =======================
for msg, icon in st.session_state.pop("toasts", []):
    st.toast(msg, icon=icon)

counts = store.counts()
apps = applications()
drafts, need = store.get_items("drafted"), store.get_items("need_email")
to_apply = [a for a in apps if stage_of(a) == "To apply"]
submitted = [a for a in apps if stage_of(a) != "To apply"]
responded = [a for a in submitted if stage_of(a) in RESPONDED]
followups = [a for a in apps if a["status"] == "sent" and stage_of(a) == "Applied" and a["data"].get("thread_id")
             and not a["data"].get("followup_at") and applied_on(a)
             and date.fromisoformat(applied_on(a)) <= TODAY - timedelta(days=FOLLOWUP_DAYS)
             and a["data"].get("snooze_until", "") <= TODAY.isoformat()]
reminders = [a for a in apps if a["data"].get("next_step") and a["data"]["next_step"] <= TODAY.isoformat()]
pending = counts.get("queued", 0) + counts.get("failed", 0)

# ======================= sidebar: collect =======================
setup = setup_status.steps()
setup_done = sum(x["done"] for x in setup if x["required"])
setup_total = sum(x["required"] for x in setup)

with st.sidebar:
    with st.form("add_posts", clear_on_submit=True):
        pasted = st.text_area("Paste posts / DMs", height=170,
                              placeholder="Paste one or many posts.\nPut a line with only --- between posts.")
        auto = st.checkbox("Analyze right away", value=True)
        add = st.form_submit_button("➕ Add posts", type="primary")
    if add and pasted.strip():
        posts = [p.strip() for p in re.split(r"^\s*-{3,}\s*$", pasted, flags=re.M) if p.strip()]
        added = sum(store.add_item(p, source="paste") for p in posts)
        notify(f"Added {added} post(s), {len(posts) - added} duplicate(s) ignored", "➕")
        if auto and added:
            analyze(st.sidebar)
        st.rerun()

    c1, c2 = st.columns(2)
    if c1.button("📥 Gmail", help="Fetch LinkedIn alerts and friend's forwards from your Gmail labels"):
        with st.spinner("Reading Gmail..."):
            fetch_gmail()
        st.rerun()
    if c2.button(f"⚡ Analyze {pending}", disabled=pending == 0, help="Run the agent on queued posts"):
        analyze(st.sidebar)
        st.rerun()
    st.caption("📋 Fastest: run `python clip_collector.py`, then select a LinkedIn post and press Ctrl+C.")

    st.divider()
    live = st.toggle("Live mode: really send emails", value=not config.DRY_RUN, key=f"live_{config.DRY_RUN}",
                     help="Off = practice mode: approved emails aren't sent and the sheet isn't written.")
    st.caption("🟢 **Live** - approved emails are sent" if live else "🧪 **Practice** - nothing is sent yet")
    if live == config.DRY_RUN:  # the user flipped the switch
        if live and setup_done < setup_total:
            st.error("Finish setup before going live.")
        else:
            config.save_env({"DRY_RUN": "false" if live else "true"})
            notify("Live mode on: approved emails will be sent" if live else "Practice mode on",
                   "🟢" if live else "🧪")
            st.rerun()
    sent_today = store.sent_today()
    st.progress(min(sent_today / max(config.DAILY_SEND_CAP, 1), 1.0),
                text=f"Emails today: {sent_today}/{config.DAILY_SEND_CAP}")
    if setup_done < setup_total:
        st.progress(setup_done / setup_total, text=f"Setup {setup_done}/{setup_total} done")
        st.page_link("views/settings.py", label="Finish setup →", icon="⚙️")
    with st.expander("ℹ️ System"):
        st.markdown(f"- LLM: `{config.llm_label()}` ×{config.LLM_CONCURRENCY}\n"
                    f"- Tools via MCP: **{'on' if config.USE_MCP else 'off'}**\n"
                    f"- LangSmith: **{'on' if config.env_bool('LANGSMITH_TRACING', False) else 'off'}** "
                    f"(project `{config.env('LANGSMITH_PROJECT', 'default')}`)\n"
                    f"- Follow-up after **{FOLLOWUP_DAYS}** days")
        st.link_button("Open LangSmith", "https://smith.langchain.com")
        if config.SHEET_ID:
            st.link_button("Open tracker sheet", f"https://docs.google.com/spreadsheets/d/{config.SHEET_ID}")

# ======================= header + KPIs =======================
if setup_done < setup_total:
    todo = [x["label"] for x in setup if x["required"] and not x["done"]]
    with st.container(border=True):
        c1, c2 = st.columns([4, 1.3], vertical_alignment="center")
        c1.markdown(f"**👋 Finish setup ({setup_done}/{setup_total})** - still to do: {', '.join(todo)}. "
                    "Everything is set up from the Settings page; you don't need to edit any files.")
        c2.page_link("views/settings.py", label="Open Settings", icon="⚙️")

left, right = st.columns([4, 1.3], vertical_alignment="center")
left.markdown(f"## Today · {TODAY.strftime('%a %d %b')}")
if right.button("🚀 Run daily check", type="primary", help="Fetch Gmail → analyze queue → check replies"):
    with st.spinner("Fetching Gmail..."):
        fetch_gmail()
    analyze(st.container())
    with st.spinner("Checking replies..."):
        check_replies()
    st.rerun()

k = st.columns(6)
k[0].metric("✉️ To approve", len(drafts))
k[1].metric("🔎 Need email", len(need))
k[2].metric("📌 Forms to fill", len(to_apply))
applied_today = sum(applied_on(a) == TODAY.isoformat() for a in submitted)
k[3].metric("📤 Applied", len(submitted), f"+{applied_today} today" if applied_today else None)
k[4].metric("💬 Responses", len(responded))
if submitted:
    k[4].caption(f"{len(responded) / len(submitted):.0%} reply rate")
k[5].metric("🔔 Due", len(followups) + len(reminders), help="Follow-ups + your next-step reminders")

nxt = ("Approve the drafts waiting in **Apply → Drafts**." if drafts else
       "Find emails for posts in **Apply → Need email**." if need else
       "Send the follow-ups in **🔔 Follow-ups**." if followups or reminders else
       f"Click **⚡ Analyze** in the sidebar - {pending} post(s) queued." if pending else
       "All clear. Collect new posts from the sidebar, or click **🚀 Run daily check**.")
st.info(f"**Next:** {nxt}", icon="👉")

tab_apply, tab_track, tab_follow, tab_insights, tab_posts = st.tabs([
    f"✉️ Apply ({len(drafts) + len(need) + len(to_apply)})", f"📋 Tracker ({len(apps)})",
    f"🔔 Follow-ups ({len(followups) + len(reminders)})", "📈 Insights", "🗂️ All posts"])

# ======================= Apply =======================
with tab_apply:
    if "apply_mode_next" in st.session_state:  # jump requested by a button on the previous run
        st.session_state["apply_mode"] = st.session_state.pop("apply_mode_next")
    mode = st.radio("Queue", ["drafts", "need", "forms"], horizontal=True, label_visibility="collapsed",
                    format_func={"drafts": f"✉️ Drafts ({len(drafts)})", "need": f"🔎 Need email ({len(need)})",
                                 "forms": f"📌 Forms to fill ({len(to_apply)})"}.get, key="apply_mode")

    if mode == "drafts":
        if not drafts:
            st.success("No drafts waiting. 🎉")
        else:
            item = drafts[pager("pg_drafts", len(drafts))]
            fp, d = item["fp"], item["data"]
            post_col, mail_col = st.columns([2, 3], gap="large")
            with post_col:
                header(item)
            with mail_col:
                to = st.text_input("To", d.get("to", ""), key=f"to_{fp}")
                subject = st.text_input("Subject", d.get("subject", ""), key=f"subj_{fp}")
                body = st.text_area("Email", d.get("body", ""), height=360, key=f"body_{fp}")
                b1, b2, b3 = st.columns(3)
                if b1.button("✅ Approve & send", key=f"send_{fp}", type="primary"):
                    res = tool("send_email", to=to, subject=subject, body=body)
                    if not res.get("ok"):
                        st.error(res["error"])
                    elif res.get("dry_run"):
                        st.info(f"Dry run: would send to **{to}**. Nothing was sent.")
                    else:
                        save_application(fp, "sent", "Applied", "Email", to=to, subject=subject, body=body,
                                         thread_id=res["thread_id"])
                        notify(f"Sent to {to}", "📨")
                        st.rerun()
                if b2.button("🔁 Redraft", key=f"re_{fp}"):
                    with st.spinner("Redrafting..."):
                        agent.draft_with_email(fp, to)
                    for key in (f"to_{fp}", f"subj_{fp}", f"body_{fp}"):
                        st.session_state.pop(key, None)
                    st.rerun()
                if b3.button("🗑️ Not interested", key=f"skip_{fp}"):
                    store.update(fp, "dismissed")
                    st.rerun()

    elif mode == "need":
        if not need:
            st.success("Every post has an email or is handled.")
        else:
            item = need[pager("pg_need", len(need))]
            fp, i = item["fp"], info(item)
            post_col, act_col = st.columns([2, 3], gap="large")
            with post_col:
                header(item)
            with act_col:
                st.markdown("**No email in this post.** Find one yourself, or apply through the form.")
                if i.get("apply_link"):
                    st.link_button("🔗 Open apply link", i["apply_link"])
                email = st.text_input("Email you found", key=f"mail_{fp}", placeholder="hr@company.com")
                if st.button("✍️ Draft email to this address", key=f"draft_{fp}", type="primary"):
                    if not agent.EMAIL_RE.fullmatch(email.strip()):
                        st.error("That doesn't look like an email address.")
                    else:
                        with st.spinner("Drafting..."):
                            agent.draft_with_email(fp, email)
                        st.session_state["apply_mode_next"] = "drafts"
                        notify("Draft ready in Drafts", "✍️")
                        st.rerun()
                st.markdown("---")
                b1, b2, b3 = st.columns(3)
                if b1.button("✅ I applied via form", key=f"formdone_{fp}"):
                    save_application(fp, "form", "Applied", "Form")
                    notify("Marked applied (form)")
                    st.rerun()
                if b2.button("📌 Save form for later", key=f"formlater_{fp}"):
                    save_application(fp, "form", "To apply", "Form")
                    st.rerun()
                if b3.button("🗑️ Not interested", key=f"dis_{fp}"):
                    store.update(fp, "dismissed")
                    st.rerun()
            with st.expander(f"Bulk: save all {len(need)} for later as forms"):
                if st.button("📌 Save all as forms to fill"):
                    for it in need:
                        save_application(it["fp"], "form", "To apply", "Form")
                    st.rerun()

    else:
        if not to_apply:
            st.success("No saved forms.")
        for item in to_apply:
            fp, i = item["fp"], info(item)
            with st.container(border=True):
                c1, c2, c3, c4 = st.columns([4, 1.4, 1.4, 1])
                c1.markdown(f"**{i.get('company') or '?'}** · {i.get('role') or '?'}  \n"
                            f"<small>saved {applied_on(item)} · via {item['source']}</small>", unsafe_allow_html=True)
                if i.get("apply_link"):
                    c2.link_button("🔗 Open form", i["apply_link"])
                if c3.button("✅ Applied", key=f"fa_{fp}"):
                    store.update(fp, applied_at=TODAY.isoformat())
                    set_stage([{"fp": fp, "stage": "Applied", "notes": item["data"].get("notes", "")}])
                    st.rerun()
                if c4.button("🗑️", key=f"fr_{fp}", help="Remove"):
                    set_stage([{"fp": fp, "stage": "Withdrawn", "notes": "Not applied"}])
                    st.rerun()

# ======================= Tracker =======================
with tab_track:
    if not apps:
        st.info("Applications appear here once you send an email or mark a form as applied. "
                "(In dry run nothing is sent, so only form applications show up.)")
    else:
        f1, f2, f3 = st.columns([2, 3, 1.2])
        q = f1.text_input("Search", placeholder="company, role, notes...", label_visibility="collapsed")
        stages = f2.multiselect("Stage", STAGES, placeholder="All stages", label_visibility="collapsed")
        method = f3.selectbox("Method", ["All", "Email", "Form"], label_visibility="collapsed")

        rows = []
        for a in apps:
            i, d = info(a), a["data"]
            rows.append({"fp": a["fp"], "Company": i.get("company") or "?", "Role": i.get("role") or "?",
                         "Stage": stage_of(a), "Applied": applied_on(a), "Method": d.get("method", "Email"),
                         "Focus": d.get("focus") or i.get("role_focus"), "To / Link": d.get("to") or i.get("apply_link"),
                         "Next step": date.fromisoformat(d["next_step"]) if d.get("next_step") else None,
                         "Notes": d.get("notes", ""), "Sheet": "✓" if d.get("logged") else "–"})
        df = pd.DataFrame(rows).set_index("fp")
        if q:
            df = df[df.apply(lambda r: q.lower() in " ".join(map(str, r.values)).lower(), axis=1)]
        if stages:
            df = df[df["Stage"].isin(stages)]
        if method != "All":
            df = df[df["Method"] == method]

        edited = st.data_editor(
            df.sort_values("Applied", ascending=False), hide_index=True, key="tracker_editor",
            disabled=["Company", "Role", "Applied", "Method", "Focus", "To / Link", "Sheet"],
            column_config={
                "Stage": st.column_config.SelectboxColumn(options=STAGES, required=True, width="small"),
                "Next step": st.column_config.DateColumn(help="Set a reminder date (shows in Follow-ups)"),
                "Notes": st.column_config.TextColumn(width="large"),
                "Sheet": st.column_config.TextColumn(width="small", help="✓ = logged to Google Sheet"),
            })
        st.caption("Change **Stage**, **Next step** or **Notes** in the table, then save.")

        b1, b2, b3, b4 = st.columns(4)
        def norm(row) -> tuple:
            ns, notes = row["Next step"], row["Notes"]
            ns = pd.Timestamp(ns).date().isoformat() if ns is not None and pd.notna(ns) and str(ns) else ""
            return row["Stage"], ("" if notes is None or pd.isna(notes) else str(notes)), ns

        if b1.button("💾 Save changes", type="primary"):
            changes = []
            for fp, row in edited.iterrows():
                new = norm(row)
                if new != norm(df.loc[fp]):
                    changes.append({"fp": fp, "stage": new[0], "notes": new[1], "next_step": new[2]})
            set_stage(changes)
            notify(f"Saved {len(changes)} change(s)" if changes else "No changes", "💾")
            st.rerun()
        if b2.button("📬 Check replies"):
            with st.spinner("Checking Gmail threads..."):
                check_replies()
            st.rerun()
        unsynced = [a for a in apps if not a["data"].get("logged")]
        if b3.button(f"⬆️ Sync {len(unsynced)} to sheet", disabled=not unsynced or config.DRY_RUN,
                     help="Log applications that aren't in the Google Sheet yet"):
            res = tool("log_rows", rows=[sheet_row(a) for a in unsynced])
            if res.get("ok"):
                for a in unsynced:
                    store.update(a["fp"], logged=True)
                notify(f"Synced {len(unsynced)} row(s)", "⬆️")
            else:
                notify(f"Sync failed: {res.get('error')}", "⚠️")
            st.rerun()
        b4.download_button("⬇️ CSV", df.to_csv().encode(), f"applications_{TODAY}.csv", "text/csv")

# ======================= Follow-ups =======================
with tab_follow:
    st.markdown(f"##### 📨 No reply after {FOLLOWUP_DAYS}+ days ({len(followups)})")
    if not followups:
        st.caption("Nothing due. Emails with no reply show up here automatically.")
    for item in followups:
        fp, i, d = item["fp"], info(item), item["data"]
        days = (TODAY - date.fromisoformat(applied_on(item))).days
        with st.expander(f"{i.get('company')} · {i.get('role')} · sent {days} days ago"):
            greet = f"Hi {i['contact_name']}," if i.get("contact_name") else "Hello Hiring Team,"
            cv = config.pick_link(config.load_profile(), d.get("focus") or "default", "cv")
            default = (f"{greet}\n\nI wanted to follow up on my application for the {i.get('role')} role at "
                       f"{i.get('company')}, which I sent on {applied_on(item)}. I'm still very interested and "
                       f"happy to share anything else that would help, or to talk at a time that suits you."
                       + (f"\n\nCV: {cv}" if cv else "") + f"\n\nBest regards,\n{signature()}")
            body = st.text_area("Follow-up (sent as a reply in the same thread)", default, height=230, key=f"fu_{fp}")
            c1, c2, c3 = st.columns(3)
            if c1.button("📨 Send follow-up", key=f"fus_{fp}", type="primary"):
                subj = d.get("subject", "")
                res = tool("send_email", to=d["to"], subject=subj if subj.lower().startswith("re:") else f"Re: {subj}",
                           body=body, thread_id=d["thread_id"])
                if not res.get("ok"):
                    st.error(res["error"])
                elif res.get("dry_run"):
                    st.info("Dry run: nothing sent.")
                else:
                    store.update(fp, followup_at=datetime.now().isoformat(timespec="seconds"))
                    set_stage([{"fp": fp, "stage": "Applied",
                                "notes": (d.get("notes", "") + f" Followed up {TODAY}.").strip()}])
                    notify("Follow-up sent", "📨")
                    st.rerun()
            if c2.button("😴 Snooze 3 days", key=f"fuz_{fp}"):
                store.update(fp, snooze_until=(TODAY + timedelta(days=3)).isoformat())
                st.rerun()
            if c3.button("👻 Mark ghosted", key=f"fug_{fp}"):
                set_stage([{"fp": fp, "stage": "Ghosted", "notes": d.get("notes", "")}])
                st.rerun()

    st.markdown(f"##### ⏰ Your reminders ({len(reminders)})")
    if not reminders:
        st.caption("Set a **Next step** date in the Tracker (e.g. interview prep) and it shows up here on that day.")
    for item in reminders:
        fp, i, d = item["fp"], info(item), item["data"]
        c1, c2 = st.columns([5, 1])
        c1.markdown(f"**{i.get('company')}** · {i.get('role')} · *{stage_of(item)}* · due {d['next_step']}"
                    + (f"  \n{d['notes']}" if d.get("notes") else ""))
        if c2.button("✔ Done", key=f"rem_{fp}"):
            set_stage([{"fp": fp, "stage": stage_of(item), "notes": d.get("notes", ""), "next_step": ""}])
            st.rerun()

# ======================= Insights =======================
with tab_insights:
    all_items = store.get_items()
    relevant = [x for x in all_items if x["status"] in ("drafted", "need_email", "sent", "form")]
    funnel = [("Collected", len(all_items)), ("Relevant", len(relevant)), ("Applied", len(submitted)),
              ("Responded", len(responded)),
              ("Interview", sum(stage_of(a) in ("Interview", "Offer") for a in submitted)),
              ("Offer", sum(stage_of(a) == "Offer" for a in submitted))]
    cols = st.columns(len(funnel))
    for n, (label, val) in enumerate(funnel):
        prev = funnel[n - 1][1] if n else None
        cols[n].metric(label, val)
        if prev:
            cols[n].caption(f"{val / prev:.0%} of {funnel[n - 1][0].lower()}")

    days = [TODAY - timedelta(days=x) for x in range(13, -1, -1)]
    per_day = pd.DataFrame({"Day": [d.strftime("%d %b") for d in days],
                            "Applications": [sum(applied_on(a) == d.isoformat() for a in submitted) for d in days]})
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**Applications per day** (last 14 days)")
        st.altair_chart(bar(per_day, "Day", "Applications", order=list(per_day["Day"])))
    with c2:
        st.markdown("**Applications by role**")
        by_focus = pd.Series([a["data"].get("focus") or "default" for a in submitted]).value_counts()
        if by_focus.empty:
            st.caption("No applications yet.")
        else:
            st.altair_chart(bar(by_focus.rename_axis("Role").reset_index(name="Applications"), "Role",
                                "Applications", horizontal=True))
    c3, c4 = st.columns(2)
    with c3:
        st.markdown("**Where posts come from**")
        src = pd.DataFrame([{"Source": x["source"].replace("gmail:", "Gmail · "),
                             "Relevant": x in relevant} for x in all_items])
        if not src.empty:
            st.dataframe(src.groupby("Source").agg(Posts=("Relevant", "size"), Relevant=("Relevant", "sum"))
                         .sort_values("Posts", ascending=False))
    with c4:
        st.markdown("**Why posts were skipped**")
        reasons = pd.Series([re.sub(r"\(.*\)|\d+", "N", x["data"].get("reason") or "?")
                             for x in all_items if x["status"] == "skipped"]).value_counts()
        if not reasons.empty:
            st.dataframe(reasons.rename_axis("Reason").reset_index(name="Posts"), hide_index=True)

# ======================= All posts =======================
with tab_posts:
    all_items = store.get_items()[::-1]
    if not all_items:
        st.caption("Nothing collected yet.")
    else:
        status_filter = st.multiselect("Status", sorted({x["status"] for x in all_items}), placeholder="All statuses")
        shown = [x for x in all_items if not status_filter or x["status"] in status_filter]
        table = pd.DataFrame([{"Collected": x["created_at"][:10], "Status": x["status"], "Source": x["source"],
                               "Company": info(x).get("company"), "Role": info(x).get("role"),
                               "Note": x["data"].get("reason"), "Post": x["text"][:100].replace("\n", " ")}
                              for x in shown])
        pick = st.dataframe(table, hide_index=True, on_select="rerun", selection_mode="single-row", key="posts_tbl")
        sel = pick.selection.rows if pick and pick.selection else []
        if sel:
            item = shown[sel[0]]
            with st.container(border=True):
                st.markdown(f"**{info(item).get('company') or 'Post'}** · status `{item['status']}`")
                st.text(item["text"])
                c1, c2 = st.columns(2)
                if c1.button("🔁 Re-analyze", key="reanalyze"):
                    store.update(item["fp"], "queued")
                    notify("Re-queued. Click ⚡ Analyze in the sidebar.", "🔁")
                    st.rerun()
                if item["status"] not in ("sent", "dismissed") and c2.button("🗑️ Dismiss", key="dismiss_any"):
                    store.update(item["fp"], "dismissed")
                    st.rerun()
        else:
            st.caption("Click a row to see the full post and actions.")
