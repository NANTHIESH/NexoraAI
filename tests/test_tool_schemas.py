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
from nexora.config import load_config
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



# --------------------------------------------------------------------------- months and years outside the data
def test_money_request_for_a_month_outside_the_data_is_answered_by_rules(tiny_world: Path) -> None:
    message = agent.period_problem("give me report on 1999 september monthly expsense")
    assert message and "no data for September 1999" in message and "2025-11 to 2026-10" in message
    out = agent.run("give me report on 1999 september monthly expsense")
    assert out["plan"] == [] and out["answer_source"] == "rules" and out["stats"]["model_calls"] == 0


def test_policy_questions_are_not_blocked_by_a_year(tiny_world: Path) -> None:
    assert agent.period_problem("What was our leave policy in 1999?") is None
    assert agent.period_problem("What is the 2026 holiday list?") is None


def test_a_named_month_is_passed_to_the_financial_tool(tiny_world: Path) -> None:
    plan = agent.refine_plan("How much did we spend in September 2026?",
                             [{"tool": "get_financial_summary", "args": {"period": "monthly"}}])
    assert plan[0]["args"] == {"period": "monthly", "month": "2026-09"}
    latest = agent.refine_plan("How much did we spend?",
                               [{"tool": "get_financial_summary", "args": {"period": "monthly"}}])
    assert "month" not in latest[0]["args"]


def test_financial_summary_for_a_month_uses_that_month(tiny_world: Path) -> None:
    sep, last = agent.get_financial_summary("monthly", "2026-09"), agent.get_financial_summary("monthly")
    assert (sep["from"], sep["to"]) == ("2026-09-01", "2026-09-30") and last["to"] == "2026-10-31"
    assert "no data for 1999-09" in agent.get_financial_summary("monthly", "1999-09")["error"]
    assert sep["headline"].startswith("From 2026-09-01 to 2026-09-30 the company spent")


def test_cost_increase_comes_with_a_sentence_that_cannot_swap_the_numbers(tiny_world: Path) -> None:
    for item in agent.get_financial_summary("monthly")["biggest_cost_increases"]:
        assert item["plain"].startswith(f"{item['category']} rose by ")
        assert f"{item['previous_period_eur']:,.2f} EUR to {item['this_period_eur']:,.2f} EUR" in item["plain"]


def test_a_subscription_question_without_money_words_does_not_call_the_financial_tool() -> None:
    plan = [{"tool": "get_subscription_usage", "args": {"unused_only": True}},
            {"tool": "get_financial_summary", "args": {"period": "monthly"}}]
    kept = agent.refine_plan("Find unused subscriptions, analyse their costs and recommend which to cancel", list(plan))
    assert [s["tool"] for s in kept] == ["get_subscription_usage"]
    money = agent.refine_plan("Which subscriptions are unused and how much did we spend overall?", list(plan))
    assert len(money) == 2


def test_month_argument_must_look_like_a_month() -> None:
    assert validate_args("get_financial_summary", {"period": "monthly", "month": "2026-09"})["month"] == "2026-09"
    assert "month" not in validate_args("get_financial_summary", {"period": "monthly", "month": "September"})
    assert "month" not in validate_args("get_financial_summary", {"period": "monthly", "month": "2026-13"})


def test_the_subscription_a_request_asks_about_is_passed_to_the_tool(tiny_world: Path) -> None:
    plan = [{"tool": "get_subscription_usage", "args": {"time_period": "monthly"}}]
    assert agent.refine_plan("What does Slack cost per month?", [dict(plan[0], args=dict(plan[0]["args"]))]
                             )[0]["args"]["subscription_name"] == "Slack"
    unknown = agent.refine_plan("What does Photoshop cost per month?", [dict(plan[0], args=dict(plan[0]["args"]))])
    assert unknown[0]["args"]["subscription_name"] == "Photoshop"  # the tool then says "no subscription named"
    general = agent.refine_plan("Which subscriptions are unused?", [dict(plan[0], args=dict(plan[0]["args"]))])
    assert "subscription_name" not in general[0]["args"]


def test_an_unknown_subscription_name_is_an_error_not_an_empty_list(tiny_world: Path,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agent, "_cfg", load_config)  # the detectors need the real thresholds; the data stays temporary
    out = agent.get_subscription_usage("monthly", subscription_name="Photoshop")
    assert "No subscription named 'Photoshop'" in out["error"] and "Slack" in out["known"]
    assert agent.get_subscription_usage("monthly", subscription_name="Slack")["count"] == 1


def test_plan_repairs_for_a_weak_model(tiny_world: Path) -> None:
    def fresh(*tools: tuple[str, dict]) -> list[dict]:
        return [{"tool": name, "args": dict(args)} for name, args in tools]

    only_docs = agent.refine_plan("What does Slack cost per month?",
                                  fresh(("search_company_knowledge", {"query": "x"})))
    assert [s["tool"] for s in only_docs] == ["get_subscription_usage"]
    assert only_docs[0]["args"]["subscription_name"] == "Slack"
    policy = agent.refine_plan("What is our leave policy?", fresh(("search_company_knowledge", {"query": "x"})))
    assert [s["tool"] for s in policy] == ["search_company_knowledge"]  # no listed tool named: untouched
    report = agent.refine_plan("Prepare a monthly business performance report using our financial data",
                               fresh(("get_financial_summary", {"period": "monthly"})))
    assert [s["tool"] for s in report] == ["get_financial_summary", "get_project_tasks"]
    money_only = agent.refine_plan("How much money did we spend this month?",
                                   fresh(("get_financial_summary", {"period": "monthly"})))
    assert [s["tool"] for s in money_only] == ["get_financial_summary"]
    year = agent.refine_plan("What was our total income over the last year?",
                             fresh(("get_financial_summary", {"period": "monthly"})))
    assert year[0]["args"]["period"] == "yearly"
    week = agent.refine_plan("Give me the weekly spending", fresh(("get_financial_summary", {"period": "monthly"})))
    assert week[0]["args"]["period"] == "weekly"


def test_a_single_subscription_comes_with_a_headline_sentence(tiny_world: Path,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agent, "_cfg", load_config)
    out = agent.get_subscription_usage("monthly", subscription_name="Slack")
    assert out["headline"].startswith("Slack costs 108.75 EUR per month, with 15 seats")
    assert "headline" not in agent.get_subscription_usage("monthly")
    assert validate_output("get_subscription_usage", out)[0]
