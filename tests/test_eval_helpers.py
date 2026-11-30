"""Tests for the number check used by the agent evaluation (evaluation/eval_agent.py)."""

from __future__ import annotations

from evaluation.eval_agent import has_number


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
