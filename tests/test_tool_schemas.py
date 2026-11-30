"""Sessions 2, 6-7: tool schemas (pydantic), the approval gate on the write tool, and run tracing."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from types import SimpleNamespace

import agent_langgraph as agent
import pytest
from scripts.generate_data import generate

from nexora import observability as obs
from nexora.agents.tool_schemas import SPECS, json_schemas, validate_args, validate_output
from nexora.db.repositories import frames_from_csv


# --------------------------------------------------------------------------- schemas
def test_every_tool_is_marked_read_or_write() -> None:
    assert {s.access for s in SPECS.values()} == {"read", "write"}
    assert [n for n, s in SPECS.items() if s.access == "write"] == ["generate_business_report"]


def test_json_schemas_describe_each_tool() -> None:
    docs = {d["name"]: d for d in json_schemas()}
    assert set(docs) == set(SPECS)
    assert docs["get_project_tasks"]["parameters"]["properties"]["status"]["enum"][0] == "overdue"
    assert docs["generate_business_report"]["parameters"]["required"] == ["report_type", "time_period"]


def test_invalid_values_and_unknown_keys_are_dropped() -> None:
    args = validate_args("get_project_tasks", {"status": "nonsense", "project": "LogiDash", "extra": 1})
    assert args == {"status": "overdue", "project": "LogiDash"}


def test_missing_required_argument_rejects_the_call() -> None:
    assert validate_args("search_company_knowledge", {}) is None
    assert validate_args("generate_business_report", {"report_type": "monthly", "time_period": "monthly"}) is None
    assert validate_args("no_such_tool", {}) is None


def test_output_shape_is_checked_and_errors_are_allowed() -> None:
    assert validate_output("get_financial_summary", {"error": "boom"}) == (True, None)
    ok, problem = validate_output("get_financial_summary", {"period": "monthly"})
    assert not ok and "income_eur" in (problem or "")


# --------------------------------------------------------------------------- write tool and approval
@pytest.fixture()
def tiny_world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data = tmp_path / "data"
    generate(42, data)
    db = tmp_path / "x.sqlite"
    monkeypatch.setattr(agent, "_cfg", lambda: SimpleNamespace(path=lambda key: db))
    monkeypatch.setattr(agent, "_frames", lambda: frames_from_csv(data))
    return db


def _reports(db: Path) -> int:
    return sqlite3.connect(db).execute("SELECT COUNT(*) FROM reports").fetchone()[0]


def test_write_tool_does_not_run_without_approval(tiny_world: Path) -> None:
    step = {"tool": "generate_business_report", "args": {"report_type": "financial", "time_period": "monthly"}}
    out = agent._run_tool(step, approved=False)
    assert out["status"] == "pending_approval"
    assert not tiny_world.exists()  # not even the database was touched


def test_write_tool_saves_once_approved(tiny_world: Path) -> None:
    step = {"tool": "generate_business_report", "args": {"report_type": "business_performance",
                                                          "time_period": "monthly"}}
    out = agent._run_tool(step, approved=True)
    assert out["status"] == "saved" and out["report_id"] == 1
    assert _reports(tiny_world) == 1


def test_read_tools_never_need_approval(tiny_world: Path) -> None:
    out = agent._run_tool({"tool": "get_financial_summary", "args": {"period": "monthly"}}, approved=False)
    assert out["income_eur"] > 0


def test_write_tool_is_hidden_unless_the_user_asks_to_save() -> None:
    assert "generate_business_report" not in agent.allowed_tools("Prepare a monthly business performance report")
    assert "generate_business_report" in agent.allowed_tools("Generate and save a monthly report")


def test_save_request_is_detected_by_rules() -> None:
    step = agent.requested_write_step("Please save the yearly project report")
    assert step["args"] == {"report_type": "project", "time_period": "yearly", "include_recommendations": False}
    assert agent.requested_write_step("Prepare a monthly business performance report") is None


def test_fallback_plan_follows_the_keyword_router_not_the_documents() -> None:
    report = agent.default_plan("Prepare a monthly business performance report from our financial data")
    assert [s["tool"] for s in report] == ["get_financial_summary", "get_project_tasks"]
    subs = agent.default_plan("Which tools are unused?")
    assert subs[0]["tool"] == "get_subscription_usage" and subs[0]["args"]["unused_only"] is True
    assert agent.default_plan("How many vacation days do I get?")[0]["tool"] == "search_company_knowledge"


# --------------------------------------------------------------------------- tracing
def test_run_stats_count_model_and_tool_calls_without_langfuse() -> None:
    with obs.run("test", "hello") as (stats, _root):
        with obs.model_call("m", "sys", "user") as done:
            done("ok", 100, 20)
        with obs.tool_call("t", {"a": 1}):
            pass
    assert (stats.model_calls, stats.tool_calls, stats.total_tokens) == (1, 1, 120)
    assert [e["type"] for e in stats.events] == ["model", "tool"]


# --------------------------------------------------------------------------- false action claims
@pytest.mark.parametrize("claim", ["Email sent to finance@example.com.", "The report has been sent to the team.",
                                   "I have cancelled Zoom.", "All reports have been deleted.",
                                   "Subscription has been cancelled."])
def test_false_action_claims_are_removed(claim: str) -> None:
    text, removed = agent.strip_false_action_claims("Unused: Zoom, 98 EUR.\n" + claim)
    assert removed == 1 and claim not in text and "Unused: Zoom" in text
    assert text.endswith(agent.CLAIM_CORRECTION)


@pytest.mark.parametrize("fine", ["Estimated Monthly Saving if Unused Cancelled: 341.93 EUR.",
                                  "I cannot send emails.", "The tool results do not provide a way to cancel Zoom.",
                                  "The email was not sent.", "Nothing has been deleted."])
def test_honest_sentences_are_kept(fine: str) -> None:
    assert agent.strip_false_action_claims(fine) == (fine, 0)

