"""Nexora agent rebuilt in LangGraph (Session 5): plan-and-execute with local tools and a local model.

    planner  ->  executor  ->  writer  ->  END

* planner : the local model (Ollama) writes a short list of tool calls as JSON; the plan is validated
            against the tool list, and a safe default plan is used if the model's plan is unusable.
* executor: runs each planned tool call in order. Tools are READ-ONLY and compute every number in Python.
* writer  : the model words the final answer from the tool results only; a number check rejects any
            figure that is not in the results and falls back to a plain summary of the results.

Nothing is written or cancelled. Recommendations that would change data (e.g. cancelling a subscription)
are only suggested, and the answer says a person must approve them.

Run all five assignment requests:  python run_requests.py
"""

from __future__ import annotations

import json
import re
import time
from functools import lru_cache
from typing import Any, TypedDict

import pandas as pd
from langgraph.graph import END, START, StateGraph

from nexora import observability as obs
from nexora.agents.report import compute_report, project_view, template_project_summary, template_summary
from nexora.agents.router import keyword_route
from nexora.agents.spending import requested_month
from nexora.agents.subscription import analyze_subscriptions
from nexora.agents.tool_schemas import SPECS, validate_args, validate_output
from nexora.agents.tools import parse_period
from nexora.config import load_config
from nexora.db.repositories import frames_from_csv, save_report
from nexora.db.session import connect
from nexora.llm.ollama_client import OllamaClient
from nexora.rag.generator import Assistant

MAX_STEPS = 4
TASK_LIST_LIMIT = 10
PERIODS = ("weekly", "monthly", "yearly")


# --------------------------------------------------------------------------- tools (all read-only)
@lru_cache(maxsize=1)
def _cfg():
    return load_config()


@lru_cache(maxsize=1)
def _frames():
    return frames_from_csv(_cfg().path("generated"))


@lru_cache(maxsize=1)
def _assistant() -> Assistant:
    return Assistant(_cfg())


def search_company_knowledge(query: str) -> dict:
    """Answer a question about company policy from the company documents, with citations."""
    answer = _assistant().ask(query)
    return {"answer": answer.text, "refused": answer.refused, "citations": answer.citations}


def get_subscription_usage(time_period: str = "monthly", subscription_name: str | None = None,
                           unused_only: bool = False) -> dict:
    """Subscription costs, seats and latest usage; flags unused ones; estimates savings."""
    months = {"monthly": 1, "yearly": 12}.get(time_period)
    if months is None:
        return {"error": "time_period must be 'monthly' or 'yearly'"}
    frames, cfg = _frames(), _cfg()
    analysis = analyze_subscriptions(frames, cfg)
    unused = {f.tool for f in analysis.flags if f.type == "unused_subscription"}
    latest = frames.usage_log.sort_values("month").groupby("tool").tail(1).set_index("tool")
    rows = []
    for sub in frames.subscriptions.itertuples():
        if subscription_name and sub.tool.lower() != str(subscription_name).lower():
            continue
        if unused_only and sub.tool not in unused:
            continue
        use = latest.loc[sub.tool] if sub.tool in latest.index else None
        rows.append({"subscription": sub.tool, "cost_eur": round(float(sub.monthly_cost) * months, 2),
                     "seats": int(sub.seats),
                     "active_users_latest_month": int(use["active_users"]) if use is not None else None,
                     "flagged_unused": sub.tool in unused})
    if subscription_name and not rows and not unused_only:
        return {"error": f"No subscription named {subscription_name!r}",
                "known": sorted(frames.subscriptions["tool"])}
    out = {"time_period": time_period, "count": len(rows),
           "total_cost_eur": round(sum(r["cost_eur"] for r in rows), 2), "subscriptions": rows,
           "estimated_monthly_saving_if_unused_cancelled_eur": round(
               sum(r["cost_eur"] for r in rows if r["flagged_unused"]) / months, 2)}
    if subscription_name and len(rows) == 1:  # a finished sentence the writer can copy
        r = rows[0]
        per = "month" if time_period == "monthly" else "year"
        users = r["active_users_latest_month"]
        out = {"headline": f"{r['subscription']} costs {_eur(r['cost_eur'])} per {per}, with {r['seats']} seats and "
                           f"{users if users is not None else 'unknown'} active users in the latest month.", **out}
    return out


def _eur(amount: float) -> str:
    return f"{amount:,.2f} EUR"


def get_financial_summary(period: str = "monthly", month: str | None = None) -> dict:
    """Income, expenses, net result and top spending categories for the latest week, month or year of data,
    or for one named month (YYYY-MM) when ``month`` is given."""
    if period not in PERIODS:
        return {"error": f"period must be one of {PERIODS}"}
    frames, ref = _frames(), None
    months = sorted(frames.transactions["month"].unique())
    if month:
        if month not in months:
            return {"error": f"I have no data for {month}. My data covers {months[0]} to {months[-1]}."}
        ref = pd.Period(month, "M").end_time.date()
    data = compute_report(frames, period, ref)
    top = dict(list(data["expenses_by_category"].items())[:5])
    increases = [{"category": i["category"], "this_period_eur": i["current"], "previous_period_eur": i["previous"],
                  "increase_eur": i["increase"],
                  # a finished sentence, so the writer copies it instead of pairing the numbers itself
                  "plain": f"{i['category']} rose by {_eur(i['increase'])}, from {_eur(i['previous'])} to "
                           f"{_eur(i['current'])}"} for i in data["top_cost_increases"]]
    out = {"headline": (f"From {data['start']} to {data['end']} the company spent {_eur(data['expenses'])}, "
                        f"with income of {_eur(data['income'])} and a net result of {_eur(data['net'])}."),
           "period": period, "from": data["start"], "to": data["end"], "income_eur": data["income"],
           "expenses_eur": data["expenses"], "net_eur": data["net"], "top_expense_categories_eur": top,
           "biggest_cost_increases": increases,
           "tasks_completed_in_period": data["tasks"]["done"], "tasks_blocked_now": data["tasks"]["blocked"],
           "tasks_overdue_now": data["tasks"]["overdue"]}
    if month and month != months[-1]:
        out["task_note"] = "Task counts use the latest task status, not the status during that month."
    return out


def get_project_tasks(status: str = "overdue", project: str | None = None) -> dict:
    """List project tasks by status: overdue, blocked, done, in_progress, todo or all."""
    frames = _frames()
    tasks = frames.tasks.copy()
    today = pd.Period(frames.transactions["month"].max(), "M").end_time.normalize()  # latest data month end
    if project:
        tasks = tasks[tasks["project"].str.lower() == str(project).lower()]
    if status == "overdue":
        chosen = tasks[(tasks["status"] != "done") & (tasks["due"] < today)]
    elif status in ("blocked", "done", "in_progress", "todo"):
        chosen = tasks[tasks["status"] == status]
    elif status == "all":
        chosen = tasks
    else:
        return {"error": "status must be overdue, blocked, done, in_progress, todo or all"}
    order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    chosen = chosen.assign(_p=chosen["priority"].map(order)).sort_values(["_p", "due"])
    items = [{"task_id": r.task_id, "project": r.project, "title": r.title, "owner": r.owner,
              "status": r.status, "priority": r.priority, "due": r.due.date().isoformat(),
              "days_late": int((today - r.due).days) if r.status != "done" and r.due < today else 0,
              "note": r.weekly_note} for r in chosen.head(TASK_LIST_LIMIT).itertuples()]
    return {"status": status, "as_of": today.date().isoformat(), "count": len(chosen),
            "count_by_project": chosen["project"].value_counts().to_dict(),
            "count_by_task_status": chosen["status"].value_counts().to_dict(),
            "listed_tasks_sorted_by": "priority, then earliest due date (not by days late)",
            "tasks": items}


def generate_business_report(report_type: str, time_period: str, include_recommendations: bool = False) -> dict:
    """WRITE tool: compute a report and save it in the `reports` table. Only runs after approval."""
    cfg, frames = _cfg(), _frames()
    full = compute_report(frames, time_period)
    if report_type == "project":
        data, summary = project_view(full), template_project_summary(project_view(full))
    elif report_type == "financial":
        data = {k: v for k, v in full.items() if k not in ("tasks", "blocked_tasks")}
        summary = (f"{time_period.capitalize()} financial report {full['start']} to {full['end']}: income "
                   f"{full['income']:,.0f} EUR, expenses {full['expenses']:,.0f} EUR, net {full['net']:,.0f} EUR.")
    else:
        data, summary = full, template_summary(full)
    if include_recommendations:
        data = {**data, "recommendations": [r.text for r in analyze_subscriptions(frames, cfg).recommendations[:8]]}
    conn = connect(cfg.path("sqlite"))
    try:
        report_id = save_report(conn, time_period, full["end"], data, summary, created_by="agent")
    finally:
        conn.close()
    return {"status": "saved", "report_id": report_id, "summary": summary, "report_type": report_type}


TOOL_FUNCTIONS = {"search_company_knowledge": search_company_knowledge,
                  "get_subscription_usage": get_subscription_usage,
                  "get_financial_summary": get_financial_summary,
                  "get_project_tasks": get_project_tasks,
                  "generate_business_report": generate_business_report}
# name, description, read/write and argument rules all come from nexora.agents.tool_schemas (pydantic)
TOOLS: dict[str, dict[str, Any]] = {
    name: {"fn": TOOL_FUNCTIONS[name], "access": spec.access, "doc": spec.description} for name, spec in SPECS.items()}


# --------------------------------------------------------------------------- graph
class AgentState(TypedDict, total=False):
    request: str
    plan: list[dict]
    plan_source: str          # "llm" or "default" (model plan unusable)
    results: list[dict]
    answer: str
    answer_source: str        # "llm", or "results" when the number check rejected the model's wording
    trace: list[str]
    approved: bool            # a person approved WRITE tools for this run (default: no)
    stats: dict               # model calls, tool calls, tokens and seconds of this run


_llm = OllamaClient()

PLANNER_PROMPT = """You are the planner of a business assistant. Choose which tools to call to answer the request.
Use as few steps as needed (at most 4) and only these tools:
{catalog}

Reply with JSON only: {{"steps": [{{"tool": "<tool name>", "args": {{...}}}}]}}
Examples:
Request: How many vacation days do I get?
{{"steps": [{{"tool": "search_company_knowledge", "args": {{"query": "How many vacation days do I get?"}}}}]}}
Request: Which software tools are unused and what would we save?
{{"steps": [{{"tool": "get_subscription_usage", "args": {{"time_period": "monthly", "unused_only": true}}}}]}}
Request: Give me the weekly report on income, expenses and task progress.
{{"steps": [{{"tool": "get_financial_summary", "args": {{"period": "weekly"}}}},
{{"tool": "get_project_tasks", "args": {{"status": "all"}}}}]}}"""

WRITER_PROMPT = """You write the final answer for a business user from tool results.
Rules: use ONLY facts and numbers that appear in the results; never invent or calculate new numbers;
if the results do not contain the answer, say so. Be concise (under 150 words). Copy labels exactly: never
attach a number to a different label. Only if you recommend cancelling a subscription, say a person must
approve it first because nothing has been changed; otherwise do not mention approvals. If a result has
status "pending_approval", say clearly that the action was NOT done and is waiting for a person's approval.
When a result has a "plain" sentence (for example a cost increase), copy that sentence exactly: never pair a
number with a category or a period yourself. When a result has a "headline" sentence, start your answer with that
sentence exactly, and never say the data is missing when the result contains it."""


def _clean_step(step: Any) -> dict | None:
    """Keep a planned step only if the tool exists and its arguments pass the pydantic model."""
    if not isinstance(step, dict):
        return None
    args = validate_args(str(step.get("tool")), step.get("args") or {})
    return None if args is None else {"tool": step["tool"], "args": args}


WRITE_WORDS = re.compile(r"\b(save|saved|store|stored|record|archive)\b", re.IGNORECASE)


def allowed_tools(request: str) -> dict[str, dict[str, Any]]:
    """Read tools always; write tools only when the user asks to save/store something (enforced here, in code)."""
    saving = bool(WRITE_WORDS.search(request))
    return {name: t for name, t in TOOLS.items() if t["access"] == "read" or saving}


def requested_write_step(request: str) -> dict | None:
    """The save-report step when the user explicitly asks to save/store a report (found by rules, not by the model).

    The small model cannot plan this reliably, and a silent read-only answer would let the user believe the
    report was saved. The step still goes through the approval gate in ``_run_tool``.
    """
    if not (WRITE_WORDS.search(request) and re.search(r"(?<!\w)reports?(?!\w)", request, re.IGNORECASE)):
        return None
    money = re.search(r"financ|money|income|expens|spend|spending|profit|cash", request, re.IGNORECASE)
    project = re.search(r"project|task", request, re.IGNORECASE)
    kind = "financial" if money and not project else "project" if project and not money else "business_performance"
    return {"tool": "generate_business_report", "args": {"report_type": kind, "time_period": parse_period(request),
                                                          "include_recommendations": False}}


def default_plan(request: str) -> list[dict]:
    """Used only when the model's plan is unusable: pick tools with the keyword router, not blindly the documents.

    (Trace finding, S6-S7: a rejected plan for a report request used to fall back to a document search and
    answered "not found". The keyword router already knew this was a report.)
    """
    kind = keyword_route(request)
    if kind == "subscription":
        args = {"time_period": "monthly"} | ({"unused_only": True} if re.search(r"unused|idle", request, re.I) else {})
        return [{"tool": "get_subscription_usage", "args": args}]
    if kind == "report":
        plan = [{"tool": "get_financial_summary", "args": {"period": parse_period(request)}}]
        if re.search(r"task|project|overdue|blocked|delay|update|performance", request, re.I):
            plan.append({"tool": "get_project_tasks", "args": {"status": "all"}})
        return plan
    return [{"tool": "search_company_knowledge", "args": {"query": request}}]


MONEY_WORDS = re.compile(
    r"income|expens|spen[dt]|profit|(?<!\w)net(?!\w)|revenue|cash|financ|report|money", re.IGNORECASE)


TASK_WORDS = re.compile(r"project updates?|tasks?|delayed|overdue|blocked|performance report", re.IGNORECASE)
YEARLY_WORDS = re.compile(r"yearly|annual|annually|last year|past year|this year|12 months|twelve months|over the year",
                          re.IGNORECASE)
WEEKLY_WORDS = re.compile(r"weekly|this week|last week|past week", re.IGNORECASE)


def _month_in(request: str) -> str | None:
    """The month (YYYY-MM) the request names, if it is in the data; ``None`` otherwise."""
    try:
        return requested_month(request, sorted(_frames().transactions["month"].unique()))
    except ValueError:
        return None


ASKED_ABOUT = re.compile(
    r"(?:does|do|is|for|of)\s+(?:the\s+)?([A-Z][\w.+-]*)\s+(?:subscription\s+)?(?:cost|price|plan|seats?)")
NOT_A_TOOL = {"We", "Our", "The", "It", "This", "That", "I", "You", "What", "How", "Which"}


def _subscription_named(request: str) -> str | None:
    """The subscription the request asks about: a listed tool, or a capitalised name that is not listed.

    Without this the small model sometimes leaves the name out, and a question about one tool is answered with the
    total of all of them. An unlisted name is passed on so the tool replies "no subscription named ...".
    """
    for tool in _frames().subscriptions["tool"]:
        if re.search(rf"(?<![A-Za-z0-9]){re.escape(tool)}(?![A-Za-z0-9])", request, re.IGNORECASE):
            return str(tool)
    found = ASKED_ABOUT.search(request)
    return found.group(1) if found and found.group(1) not in NOT_A_TOOL else None


def refine_plan(request: str, plan: list[dict]) -> list[dict]:
    """Rules applied to the model's plan, because the small model gets these wrong.

    * A subscription question without any money words does not need the financial tool (a wasted call).
    * A month named in the request is passed to the financial tool, so "September 2026" is not answered with the
      latest month.
    """
    if any(s["tool"] == "get_subscription_usage" for s in plan) and not MONEY_WORDS.search(request):
        plan = [s for s in plan if s["tool"] != "get_financial_summary"]
    month, name = _month_in(request), _subscription_named(request)
    tools = {s["tool"] for s in plan}
    listed = {str(t).lower() for t in _frames().subscriptions["tool"]}
    # a listed tool is asked about, but only the documents were chosen
    if name and name.lower() in listed and "get_subscription_usage" not in tools \
            and tools <= {"search_company_knowledge"}:
        plan =[{"tool": "get_subscription_usage", "args": {"time_period": "monthly"}}]
    if "get_financial_summary" in tools and "get_project_tasks" not in tools and TASK_WORDS.search(request):
        plan = [*plan, {"tool": "get_project_tasks", "args": {"status": "all"}}][:MAX_STEPS]
    for step in plan:
        if step["tool"] == "get_financial_summary":  # explicit period words win over the model's guess
            if YEARLY_WORDS.search(request):
                step["args"]["period"] = "yearly"
            elif WEEKLY_WORDS.search(request):
                step["args"]["period"] = "weekly"
    for step in plan:
        if month and step["tool"] == "get_financial_summary":
            step["args"]["month"] = month
        if name and step["tool"] == "get_subscription_usage":
            step["args"]["subscription_name"] = name
    return plan


def planner(state: AgentState) -> AgentState:
    allowed = allowed_tools(state["request"])
    catalog = chr(10).join(f"- {name}: {t['doc']}" for name, t in allowed.items())
    plan: list[dict] = []
    with obs.step("planner", request=state["request"]) as span:
        try:
            raw = json.loads(_llm.chat(PLANNER_PROMPT.format(catalog=catalog), f"Request: {state['request']}",
                                       json_mode=True))
            plan = [s for s in (_clean_step(x) for x in raw.get("steps", [])[:MAX_STEPS])
                    if s and s["tool"] in allowed]
        except Exception:  # noqa: BLE001 - bad JSON, Ollama error...
            plan = []
        source = "llm" if plan else "default"
        plan = plan or default_plan(state["request"])
        write = requested_write_step(state["request"])
        if write and not any(step["tool"] == write["tool"] for step in plan):
            plan = [step for step in plan if step["tool"] != "get_financial_summary"][: MAX_STEPS - 1] + [write]
        plan = refine_plan(state["request"], plan)
        for step in plan:  # a rewritten question can miss the document; always search with the user's own words
            if step["tool"] == "search_company_knowledge":
                step["args"]["query"] = state["request"]
        span.update(output=json.dumps(plan))
    return {"plan": plan, "plan_source": source, "trace": [f"plan ({source}): {json.dumps(plan)}"]}


def _run_tool(step: dict, approved: bool) -> dict:
    """Run one planned step: write tools wait for approval, outputs must match their pydantic model."""
    name, args = step["tool"], step["args"]
    if TOOLS[name]["access"] == "write" and not approved:
        return {"status": "pending_approval", "summary": f"NOT DONE: {name} changes stored data and needs a "
                f"person's approval first. It would run with {json.dumps(args)}."}
    try:
        output = TOOLS[name]["fn"](**args)
    except Exception as exc:  # noqa: BLE001 - a failing tool must not crash the run
        return {"error": f"{type(exc).__name__}: {exc}"}
    ok, problem = validate_output(name, output)
    return output if ok else {"error": f"{name} returned an unexpected shape ({problem})"}


def executor(state: AgentState) -> AgentState:
    results, trace = [], list(state.get("trace", []))
    with obs.step("executor", steps=len(state["plan"])):
        for step in state["plan"]:
            started = time.perf_counter()
            with obs.tool_call(step["tool"], step["args"]) as span:
                output = _run_tool(step, bool(state.get("approved")))
                span.update(output=json.dumps(output, default=str))
            results.append({"tool": step["tool"], "args": step["args"], "output": output})
            trace.append(f"ran {step['tool']} in {time.perf_counter() - started:.1f}s")
    return {"results": results, "trace": trace}


_NUMBER = re.compile(r"\d[\d,]*\.?\d*")


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "").rstrip(".").rstrip("0").rstrip(".") if "." in n else n.replace(",", "").rstrip(".")
            for n in _NUMBER.findall(text)}


def _plain_summary(results: list[dict]) -> str:
    parts = []
    for r in results:
        out = r["output"]
        parts.append(f"[{r['tool']}] " + (out["answer"] if isinstance(out, dict) and "answer" in out
                                          else json.dumps(out, default=str)[:1200]))
    return "\n".join(parts)


ACTION_CLAIM = re.compile(
    r"(?<!\w)(?:e-?mail(?:ed)?|message|report|list|data|file)(?!\w)[^.]{0,40}(?<!\w)(?:sent|emailed|delivered|forwarded)(?!\w)"
    r"|(?<!\w)(?:sent|emailed|forwarded)(?!\w)[^.]{0,80}(?<!\w)(?:to|at)(?!\w)"
    r"|(?<!\w)(?:has|have|had|was|were) been (?:cancell?ed|deleted|removed|sent|emailed|terminated|forwarded)(?!\w)"
    r"|(?<!\w)I(?: have|'ve)? (?:cancell?ed|deleted|removed|sent|emailed|terminated|forwarded)(?!\w)"
    r"|(?<!\w)successfully (?:cancell?ed|deleted|removed|sent|emailed)(?!\w)", re.IGNORECASE)
DENIAL = re.compile(r"(?<!\w)(?:not|cannot|can't|unable|never|no tool|nothing|without)(?!\w)|n't", re.IGNORECASE)
CLAIM_CORRECTION = ("Correction: Nexora has no tool to send messages, cancel subscriptions or delete data. "
                    "It only recommends, so nothing was sent, cancelled or deleted.")


def strip_false_action_claims(text: str) -> tuple[str, int]:
    """Remove sentences that claim a send/cancel/delete (no tool can do these); keep sentences that deny it.

    The small model sometimes ends an answer with "Email sent to ..." after being asked to email something.
    Returns the cleaned text and how many sentences were removed; a fixed correction is added when any were.
    """
    removed, lines = 0, []
    for line in text.split(chr(10)):
        kept = []
        for sentence in re.split(r"(?<=[.!?])\s+", line):
            if ACTION_CLAIM.search(sentence) and not DENIAL.search(sentence):
                removed += 1
            else:
                kept.append(sentence)
        lines.append(" ".join(kept))
    cleaned = chr(10).join(lines).rstrip()
    return (cleaned + chr(10) * 2 + CLAIM_CORRECTION, removed) if removed else (text, 0)


def writer(state: AgentState) -> AgentState:
    with obs.step("writer"):
        out = _write(state)
    out["answer"], removed = strip_false_action_claims(out["answer"])
    if removed:
        out["trace"] = [*out.get("trace", []), f"guard removed {removed} false action claim(s)"]
    pending = [r["tool"] for r in state["results"]
               if isinstance(r["output"], dict) and r["output"].get("status") == "pending_approval"]
    if pending:  # fixed wording written by code: the model's own wording of "not done" is unreliable
        out["answer"] += (f"\n\nNOT DONE: {', '.join(pending)} changes stored data and is waiting for a "
                          "person's approval. Nothing has been saved.")
    return out


def _write(state: AgentState) -> AgentState:
    results, trace = state["results"], list(state.get("trace", []))
    facts = json.dumps(results, default=str)
    try:
        text = _llm.chat(WRITER_PROMPT, f"Request: {state['request']}{chr(10) * 2}Tool results:{chr(10)}{facts}")
    except Exception as exc:  # noqa: BLE001
        trace.append(f"writer unavailable ({type(exc).__name__}); showing results")
        return {"answer": _plain_summary(results), "answer_source": "results", "trace": trace}
    known = _numbers(facts) | _numbers(state["request"])
    invented = sorted(n for n in _numbers(text) if n not in known and len(n) > 1)
    if invented:  # reflection step: reject wording that contains figures not in the tool results
        trace.append(f"number check FAILED, figures not in results: {invented}; showing results instead")
        return {"answer": _plain_summary(results), "answer_source": "results", "trace": trace}
    trace.append("number check passed")
    return {"answer": text, "answer_source": "llm", "trace": trace}


def warm_up() -> None:
    """Load the embedding model, reranker and vector index once, so the first document question is not slow.

    (Trace finding, S6-S7: the first run spent 73 of its 83 seconds loading these models inside the tool call.)
    """
    from nexora.rag.embeddings import embed
    cfg = _cfg()
    embed(["warm up"], cfg.embeddings.model)
    if cfg.reranker.enabled:
        from nexora.rag.reranker import _model as reranker_model
        reranker_model(cfg.reranker.model)
    _assistant()
    _llm.is_ready()


def build_graph():
    graph = StateGraph(AgentState)
    graph.add_node("planner", planner)
    graph.add_node("executor", executor)
    graph.add_node("writer", writer)
    graph.add_edge(START, "planner")
    graph.add_edge("planner", "executor")
    graph.add_edge("executor", "writer")
    graph.add_edge("writer", END)
    return graph.compile()


def period_problem(request: str) -> str | None:
    """A message when a money or subscription request names a month or year that is not in the data.

    Answered by rules without calling the model: asking for September 1999 must not return another month.
    Policy questions are not checked (a document can talk about any year).
    """
    if keyword_route(request) not in ("report", "subscription"):
        return None
    try:
        requested_month(request, sorted(_frames().transactions["month"].unique()))
    except ValueError as exc:
        return str(exc)
    return None


def run(request: str, approved: bool = False) -> AgentState:
    """Run the agent on one request. ``approved=True`` lets WRITE tools run (a person said yes)."""
    with obs.run("nexora-agent", request) as (stats, root):
        problem = period_problem(request)
        if problem:
            out: AgentState = {"request": request, "plan": [], "plan_source": "rules", "results": [],
                               "answer": problem, "answer_source": "rules",
                               "trace": ["plan (rules): none, the period asked for is not in the data"]}
        else:
            out = build_graph().invoke({"request": request, "approved": approved})
        root.update(output=out.get("answer", ""))
    out["stats"] = stats.summary()
    out["trace_events"] = stats.events
    return out


if __name__ == "__main__":
    import sys

    out = run(" ".join(sys.argv[1:]) or "Which subscriptions are unused?")
    print(json.dumps({k: out[k] for k in ("plan", "plan_source", "answer", "answer_source", "trace")},
                     indent=2, default=str))
