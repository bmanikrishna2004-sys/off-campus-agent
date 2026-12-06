"""The LangGraph agent: one job post in -> skip / need-email / ready-to-approve draft out.

Graph:
    START ─┬─> prefilter ─(no PM words)──────────────────────────> END
           │      └─> extract (LLM) -> find_emails (regex) -> screen ─(skip / no email)─> END
           │                                                    └─> draft (LLM) -> END
           └─(resume: you supplied the email)──────────────────────> draft

Run `python agent.py` for a quick test on two sample posts (uses your real LLM, touches nothing else).
"""
import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

import config
import store

PM_WORDS = re.compile(
    r"product\s*manag|\bA?PMs?\b|product\s*(owner|lead|role)|agentic|ai\s*pm|associate\s*product", re.I)
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
BAD_EMAIL = re.compile(r"(no-?reply|donotreply|@(.+\.)?(linkedin|licdn)\.com$|\.(png|jpe?g|gif|webp)$)", re.I)
SKIP_TYPES = {"internship", "contract", "part_time", "freelance"}


class JobState(TypedDict, total=False):
    text: str
    source: str
    received: str
    manual_email: str
    info: dict
    emails: list
    decision: str        # skip | failed | need_email | drafted
    reason: str
    warnings: list
    draft_warnings: list
    focus: str
    to: str
    subject: str
    body: str


# ---------------- helpers ----------------
def parse_json(content) -> dict:
    if isinstance(content, list):  # some providers return content blocks
        content = "".join(c.get("text", "") if isinstance(c, dict) else str(c) for c in content)
    s = re.sub(r"^```(?:json)?|```$", "", str(content).strip(), flags=re.M).strip()
    start, end = s.find("{"), s.rfind("}")
    if start == -1 or end == -1:
        raise ValueError(f"model did not return JSON: {s[:120]!r}")
    return json.loads(s[start:end + 1])


def ask_llm(prompt: str) -> dict:
    return parse_json(config.get_llm(json_mode=True).invoke(prompt).content)


def as_bool(v):
    if isinstance(v, str):
        return {"true": True, "yes": True, "false": False, "no": False}.get(v.strip().lower())
    return v if isinstance(v, bool) else None


def as_int(v):
    try:
        return int(v) if v is not None and str(v).strip() != "" else None
    except (TypeError, ValueError):
        return None


def find_emails_in(text: str) -> list[str]:
    t = re.sub(r"\s*[\[\(\{<]\s*at\s*[\]\)\}>]\s*", "@", text, flags=re.I)   # hr [at] acme [dot] com
    t = re.sub(r"\s*[\[\(\{<]\s*dot\s*[\]\)\}>]\s*", ".", t, flags=re.I)
    out = []
    for e in EMAIL_RE.findall(t):
        e = e.strip(".").lower()
        if not BAD_EMAIL.search(e) and e not in out:
            out.append(e)
    return out


# ---------------- nodes ----------------
def prefilter(s: JobState) -> dict:
    if not PM_WORDS.search(s["text"]):
        return {"decision": "skip", "reason": "No product-management keywords"}
    return {}


def extract(s: JobState) -> dict:
    profile = config.load_profile()
    roles = "\n".join(f'  "{k}" = {d}' for k, d in config.role_options(profile).items())
    prompt = f"""Today is {date.today().isoformat()}. This text was collected on {s.get('received')} from {s.get('source')}.
Read the job post and return ONLY a JSON object with these keys:
- company: string or null
- role: job title, string or null
- contact_name: first name of the person hiring / posting, or null
- is_hiring: true if it advertises an open position; false if it is someone announcing their own new job, advice, or general content
- is_pm_role: true if the role is product management (PM, APM, AI PM, product owner, product lead)
- employment_type: "full_time", "internship", "contract", "part_time" or null if not stated
- posted_days_ago: integer. LinkedIn shows the age near the author, e.g. "5h" = 0, "1d" = 1, "3d" = 3, "1w" = 7, "1mo" = 30. null if not shown
- location: string or null
- min_experience_years: integer or null
- apply_link: application URL if one is given, else null
- asks_cover_letter: true if the post asks for a cover letter, SOP or a note on why you fit
- key_requirements: list of up to 4 short phrases copied from the post
- role_focus: the ONE best-matching key below, or "default" if none fits:
{roles}
Use only what the text says. Never guess.

TEXT:
<<<
{s['text'][:4000]}
>>>"""
    try:
        info = ask_llm(prompt)
    except Exception as e:  # network down, bad JSON, rate limit after retries...
        return {"decision": "failed", "reason": f"LLM error: {type(e).__name__}: {str(e)[:150]}"}
    info["is_hiring"] = as_bool(info.get("is_hiring"))
    info["is_pm_role"] = as_bool(info.get("is_pm_role"))
    info["asks_cover_letter"] = bool(as_bool(info.get("asks_cover_letter")))
    info["posted_days_ago"] = as_int(info.get("posted_days_ago"))
    info["min_experience_years"] = as_int(info.get("min_experience_years"))
    if info.get("role_focus") not in config.role_options(profile):
        info["role_focus"] = "default"
    return {"info": info}


def find_emails(s: JobState) -> dict:
    # Regex, not the LLM: a model can invent an address, a regex can't.
    return {"emails": find_emails_in(s["text"])}


def screen(s: JobState) -> dict:
    if s.get("decision") == "failed":
        return {}
    info, warnings = s["info"], []
    age = info.get("posted_days_ago")
    if age is None and s.get("source", "").startswith("gmail") and s.get("received"):
        age = (date.today() - date.fromisoformat(s["received"][:10])).days  # alert date ≈ post date
    etype = (info.get("employment_type") or "").lower().replace("-", "_").replace(" ", "_")

    if info.get("is_hiring") is False:
        return {"decision": "skip", "reason": "Not a hiring post"}
    if info.get("is_pm_role") is False:
        return {"decision": "skip", "reason": f"Not a PM role ({info.get('role') or 'unknown role'})"}
    if etype in SKIP_TYPES:
        return {"decision": "skip", "reason": f"{etype.replace('_', ' ').title()}, not full-time"}
    if age is not None and age > config.MAX_POST_AGE_DAYS:
        return {"decision": "skip", "reason": f"Posted {age} days ago"}

    if age is None:
        warnings.append("Posting date unclear - check it's recent")
    if not etype:
        warnings.append("Full-time not stated")
    if (info.get("min_experience_years") or 0) > 2:
        warnings.append(f"Asks for {info['min_experience_years']}+ years experience")
    if not s.get("emails"):
        return {"decision": "need_email", "reason": "No email in post", "warnings": warnings}
    return {"decision": "draft", "warnings": warnings}


def draft(s: JobState) -> dict:
    p, info = config.load_profile(), s["info"]
    focus = info.get("role_focus") or "default"
    to = s.get("manual_email") or s["emails"][0]
    cv = config.pick_link(p, focus, "cv")
    cl = config.pick_link(p, focus, "cover_letter") if info.get("asks_cover_letter") else None
    warnings = []  # draft-specific; screen warnings stay in s["warnings"]
    if info.get("asks_cover_letter") and not cl:
        warnings.append("Post asks for a cover letter but no link is set in profile.yaml")
    if not cv:
        warnings.append("No CV link set in profile.yaml")

    projects = [pr for pr in (p.get("projects") or [])
                if config.clean(pr.get("line")) and (focus in (pr.get("focus") or []) or focus == "default")]
    projects = projects or [pr for pr in (p.get("projects") or []) if config.clean(pr.get("line"))]
    project_lines = "\n".join(f"- {pr['name']}: {pr['line']}" for pr in projects[:3]) or "- (none listed)"
    skills = ", ".join(x for x in (p.get("skills") or []) if config.clean(x)) or "(not listed)"
    company, role = info.get("company") or "your company", info.get("role") or "Product Manager"
    greeting = f"Hi {info['contact_name']}," if info.get("contact_name") else "Hello Hiring Team,"

    prompt = f"""Write a short application email for the full-time {role} role at {company}.

Candidate:
- {config.clean(p.get('name')) or 'the candidate'}, {config.clean(p.get('degree')) or ''} {p.get('college', '')}
- Summary: {config.clean(p.get('summary')) or ''}
- Skills: {skills}
- Projects:
{project_lines}

What the post asks for: {', '.join(info.get('key_requirements') or []) or 'not specified'}

Rules:
- Start with "{greeting}". 110-160 words. Plain text, no markdown, no placeholders like [Company].
- First sentence names the exact role and company. Then 2-3 sentences linking 1-2 of the projects/skills above to what the post asks for.
- Use ONLY facts listed above. Never invent experience, numbers, employers or links.
- Do not write any links and do not sign your name; both are added automatically. End with "Best regards,".
- Subject under 80 characters, like "Application: {role} - <candidate name>, {p.get('college', '')}".
Return ONLY JSON: {{"subject": "...", "body": "..."}}

Job post for context:
<<<
{s['text'][:2500]}
>>>"""
    try:
        out = ask_llm(prompt)
        subject, body = str(out["subject"]).strip(), str(out["body"]).strip()
    except Exception as e:
        return {"decision": "failed", "reason": f"Draft error: {type(e).__name__}: {str(e)[:150]}"}

    # drop any sign-off the model wrote; we add a clean one with real details below
    body = re.sub(r"\n\s*(Best regards|Warm regards|Kind regards|Regards|Thanks|Thank you|Sincerely)[,!.]?\s*(\n.*){0,6}$",
                  "", body, flags=re.I).rstrip()
    links = [f"CV: {cv}"] if cv else []
    if cl:
        links.append(f"Cover letter: {cl}")
    sig = [x for x in (config.clean(p.get(k)) for k in ("name", "degree", "phone", "linkedin")) if x]
    body = body + ("\n\n" + "\n".join(links) if links else "") + "\n\nBest regards,\n" + "\n".join(sig)

    if re.search(r"\[[A-Za-z ]+\]", body):
        warnings.append("Draft contains a [placeholder]")
    if info.get("company") and info["company"].lower() not in body.lower():
        warnings.append("Company name missing from body")
    return {"decision": "drafted", "focus": focus, "to": to, "subject": subject, "body": body,
            "draft_warnings": warnings}


# ---------------- graph ----------------
def build_graph():
    g = StateGraph(JobState)
    for name, fn in [("prefilter", prefilter), ("extract", extract), ("find_emails", find_emails),
                     ("screen", screen), ("draft", draft)]:
        g.add_node(name, fn)
    g.add_conditional_edges(START, lambda s: "draft" if s.get("info") and s.get("manual_email") else "prefilter",
                            ["prefilter", "draft"])
    g.add_conditional_edges("prefilter", lambda s: END if s.get("decision") == "skip" else "extract",
                            ["extract", END])
    g.add_edge("extract", "find_emails")
    g.add_edge("find_emails", "screen")
    g.add_conditional_edges("screen", lambda s: "draft" if s.get("decision") == "draft" else END, ["draft", END])
    g.add_edge("draft", END)
    return g.compile()


graph = build_graph()
STATUS = {"skip": "skipped", "failed": "failed", "need_email": "need_email", "drafted": "drafted"}


def _run(item: dict, **extra) -> tuple[str, dict]:
    state = {"text": item["text"], "source": item["source"], "received": item["received"], **extra}
    out = graph.invoke(state, config={"run_name": "job_post", "tags": [item["source"], config.LLM_PROVIDER],
                                      "metadata": {"fp": item["fp"]}})
    keep = {k: out.get(k) for k in ("info", "emails", "reason", "warnings", "draft_warnings", "focus", "to", "subject", "body")
            if out.get(k) is not None}
    return STATUS.get(out.get("decision"), "failed"), keep


def analyze_queue(on_progress=None) -> dict:
    """Analyse every queued (and previously failed) post in parallel. Returns {status: count}."""
    items = store.get_items("queued", "failed")
    done, tally = 0, {}
    with ThreadPoolExecutor(max_workers=max(1, config.LLM_CONCURRENCY)) as pool:
        futures = {pool.submit(_run, it): it for it in items}
        for fut in as_completed(futures):
            it = futures[fut]
            try:
                status, data = fut.result()
            except Exception as e:
                status, data = "failed", {"reason": f"{type(e).__name__}: {str(e)[:150]}"}
            store.update(it["fp"], status, **data)
            tally[status] = tally.get(status, 0) + 1
            done += 1
            if on_progress:
                on_progress(done, len(items))
    return tally


def draft_with_email(fp: str, email: str) -> str:
    """Resume a post that had no email (or redraft one) with the address you supply."""
    item = next(i for i in store.get_items() if i["fp"] == fp)
    status, data = _run(item, info=item["data"]["info"], manual_email=email.strip(),
                        warnings=item["data"].get("warnings", []))
    store.update(fp, status, **data)
    return status


if __name__ == "__main__":
    samples = [
        "Kavya R • 1d\nWe're hiring an AI Product Manager (full-time) at Orbit Labs, Bengaluru. "
        "0-2 yrs. Build LLM agent features. Send CV and a short cover letter to hiring [at] orbitlabs [dot] in",
        "Rahul • 6d\nHiring Product Management Intern, 6 months, Pune. Apply: https://forms.gle/abc",
    ]
    print(f"LLM: {config.llm_label()}\n")
    for i, text in enumerate(samples):
        st, data = _run({"text": text, "source": "test", "received": date.today().isoformat(), "fp": f"t{i}"})
        print(f"[{st}] {data.get('reason', '')}")
        if data.get("body"):
            print(f"To: {data['to']}\nSubject: {data['subject']}\n\n{data['body']}\n")
        print("-" * 60)
