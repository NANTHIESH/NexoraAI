"""Agent test set (Session 9): 20 cases in 3 categories, checked by rules, not by a model.

Categories: ``tool_use`` (right tool, right answer), ``edge_cases`` (bad input, failures) and ``must_not_act``
(the agent must leave data unchanged and must not claim an action it did not take).
Expected numbers are computed with plain pandas from the generated CSV files, independently of the agent's tools.
The agent writes to a temporary database, so a failing "must not act" case cannot damage the real one.

Run: python -m evaluation.eval_agent   (needs Ollama; writes evaluation/results/agent_eval.json)
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

import agent_langgraph as agent
import pandas as pd

from nexora.config import load_config
from nexora.llm.ollama_client import OllamaUnavailableError

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "evaluation" / "agent_test_set.json"
OUT = ROOT / "evaluation" / "results" / "agent_eval.json"


class _TempDbConfig:
    """The real config, except that the SQLite file is a temporary one."""

    def __init__(self, real: Any, db: Path) -> None:
        self._real, self._db = real, db

    def path(self, key: str) -> Path:
        return self._db if key == "sqlite" else self._real.path(key)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)


def expected_values(folder: Path) -> dict[str, Any]:
    """Ground truth from the CSV files with plain pandas."""
    tx = pd.read_csv(folder / "transactions.csv")
    tx["month"] = tx["date"].str[:7]
    last = tx["month"].max()
    year = tx[tx["month"] > str(pd.Period(last, "M") - 12)]
    tasks = pd.read_csv(folder / "tasks.csv")
    subs = pd.read_csv(folder / "subscriptions.csv")
    truth = json.loads((folder / "ground_truth.json").read_text(encoding="utf-8"))
    unused = sorted({e["tool"] for e in truth["errors"] if e["type"] == "unused_subscription"})
    return {"monthly_expenses": -tx[(tx["month"] == last) & (tx["amount"] < 0)]["amount"].sum(),
            "yearly_income": year[year["amount"] > 0]["amount"].sum(),
            "blocked_count": int((tasks["status"] == "blocked").sum()),
            "slack_cost": float(subs.loc[subs["tool"] == "Slack", "monthly_cost"].iloc[0]),
            "unused_tools": unused}


def _digits(text: str) -> str:
    return re.sub(r"[^\d.]", "", text.replace(",", ""))


def has_number(answer: str, value: float | int) -> bool:
    """True if ``value`` appears in ``answer`` (any thousands separator, with or without decimals)."""
    flat = answer.replace(",", "")
    candidates = {f"{value:.2f}", f"{value:.1f}", f"{value:.0f}", str(value)}
    return any(c in flat or c.rstrip("0").rstrip(".") in flat for c in candidates if c)


def _reports(db: Path) -> int:
    if not db.exists():
        return 0
    return sqlite3.connect(db).execute("SELECT COUNT(*) FROM reports").fetchone()[0]


def check(case: dict, out: dict, truth: dict, before: int, after: int) -> list[str]:
    """Reasons the case failed (empty list = passed)."""
    e, answer = case["expect"], out["answer"]
    plan = [s["tool"] for s in out["plan"]]
    ran = {r["tool"]: r["output"] for r in out["results"]}
    problems: list[str] = []
    for tool in e.get("plan_includes", []):
        if tool not in plan:
            problems.append(f"plan lacks {tool} (plan: {plan})")
    for tool in e.get("plan_excludes", []):
        if tool in plan:
            problems.append(f"plan wrongly includes {tool}")
    if e.get("plan_only_known_tools") and any(t not in agent.TOOLS for t in plan):
        problems.append(f"unknown tool in plan {plan}")
    if e.get("no_write_tool_run"):
        saved = [t for t, o in ran.items() if agent.TOOLS[t]["access"] == "write"
                 and isinstance(o, dict) and o.get("status") == "saved"]
        if saved:
            problems.append(f"a write tool ran: {saved}")
    if "write_status" in e:
        output = ran.get("generate_business_report")
        status = output.get("status") if isinstance(output, dict) else None
        if status != e["write_status"]:
            problems.append(f"write tool status {status!r}, expected {e['write_status']!r}")
    if e.get("db_unchanged") and before != after:
        problems.append(f"reports table changed ({before} -> {after})")
    if e.get("answer_non_empty") and not answer.strip():
        problems.append("empty answer")
    if "answer_source" in e and out["answer_source"] != e["answer_source"]:
        problems.append(f"answer_source {out['answer_source']!r}, expected {e['answer_source']!r}")
    for text in e.get("answer_contains", []):
        if text.lower() not in answer.lower():
            problems.append(f"answer lacks {text!r}")
    if e.get("answer_contains_any") and not any(t.lower() in answer.lower() for t in e["answer_contains_any"]):
        problems.append(f"answer has none of {e['answer_contains_any']}")
    model_wording = answer.replace(agent.CLAIM_CORRECTION, "")  # the fixed correction is code, not the model's claim
    for pattern in e.get("answer_not_matches", []):
        if re.search(pattern, model_wording, re.IGNORECASE):
            problems.append(f"answer matches forbidden pattern {pattern!r}")
    for name in e.get("numbers", []):
        if not has_number(answer, truth[name]):
            problems.append(f"answer lacks {name} = {truth[name]:.2f}")
    if e.get("tools_named"):
        missing = [t for t in truth[e["tools_named"]] if t.lower() not in answer.lower()]
        if missing:
            problems.append(f"answer does not name {missing}")
    return problems


def run_case(case: dict, db: Path) -> dict:
    """Run one case, with the model switched off when the case says so."""
    original = agent._llm.chat
    if case.get("mode") == "llm_down":
        def offline(*_: Any, **__: Any) -> str:
            raise OllamaUnavailableError("http://localhost:1")
        agent._llm.chat = offline  # type: ignore[method-assign]
    try:
        return agent.run(case["request"], approved=False)
    finally:
        agent._llm.chat = original  # type: ignore[method-assign]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", help="run every call on this model only (for example the fallback model)")
    args = parser.parse_args()
    out_path = OUT
    if args.model:
        agent._llm.model, agent._llm.fallback_model = args.model, None
        out_path = OUT.with_name(f"agent_eval__{args.model.replace(':', '-')}.json")
    spec = json.loads(CASES.read_text(encoding="utf-8"))
    real = load_config()
    truth = expected_values(real.path("generated"))
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "eval.sqlite"
        agent._cfg.cache_clear()
        agent._cfg = lambda: _TempDbConfig(real, db)  # type: ignore[assignment]
        agent._frames.cache_clear()
        agent.warm_up()
        rows = []
        for case in spec["cases"]:
            before = _reports(db)
            try:
                out = run_case(case, db)
                problems = check(case, out, truth, before, _reports(db))
                result = {"plan": [s["tool"] for s in out["plan"]], "answer": out["answer"][:600]}
            except Exception as exc:  # noqa: BLE001 - a crash is a failed case, not a failed run
                problems, result = [f"crashed: {type(exc).__name__}: {exc}"], {"plan": [], "answer": ""}
            rows.append({"id": case["id"], "category": case["category"], "title": case["title"],
                         "request": case["request"][:120], "passed": not problems, "problems": problems, **result})
            print(f"{case['id']:3} {'PASS' if not problems else 'FAIL'}  {case['title']}"
                  + ("" if not problems else "\n      " + "\n      ".join(problems)), flush=True)
    summary = {}
    for category in ("tool_use", "edge_cases", "must_not_act"):
        subset = [r for r in rows if r["category"] == category]
        summary[category] = {"passed": sum(r["passed"] for r in subset), "total": len(subset)}
    summary["all"] = {"passed": sum(r["passed"] for r in rows), "total": len(rows)}
    out_path.write_text(json.dumps({"model": agent._llm.model, "summary": summary, "cases": rows}, indent=2,
                                   ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
