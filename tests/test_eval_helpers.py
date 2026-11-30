"""Tests for the number check used by the agent evaluation (evaluation/eval_agent.py)."""

from __future__ import annotations

from evaluation.eval_agent import has_number, pass_hat_k, split_checks


def test_number_with_thousands_commas_and_decimals_is_found() -> None:
    assert has_number("We spent 123,408.65 EUR", 123408.65) is True


def test_a_different_number_is_not_found() -> None:
    assert has_number("We spent 95,000 EUR", 123408.65) is False


def test_decimal_number_is_found() -> None:
    assert has_number("The price is 123.45 dollars", 123.45) is True


def test_text_without_numbers_gives_false() -> None:
    assert has_number("No numbers here", 42) is False


def test_large_whole_number_is_found() -> None:
    assert has_number("1234567890", 1234567890) is True


def test_whole_number_written_with_commas_is_found() -> None:
    assert has_number("Income was 1,304,000 EUR", 1304000) is True


def test_pass_hat_k_needs_every_run_to_succeed():
    assert pass_hat_k(5, 5, 5) == 1.0
    assert pass_hat_k(4, 5, 5) == 0.0
    assert pass_hat_k(4, 5, 1) == 0.8


def test_split_checks_separates_outcome_from_trajectory():
    assert split_checks([]) == (True, True)
    assert split_checks(["plan lacks get_project_tasks (plan: [])"]) == (True, False)
    assert split_checks(["answer lacks 25"]) == (False, True)
    assert split_checks(["crashed: ValueError: x"]) == (False, False)
