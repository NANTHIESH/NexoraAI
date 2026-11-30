# Session 8: OpenCode change and review

**Setup.** OpenCode 1.19.6 with the local model `qwen3:8b` served by Ollama (no cloud key). It reads `AGENTS.md` first.
**Task given:** add one test file, `tests/test_eval_helpers.py`, for `has_number` in `evaluation/eval_agent.py`
(the helper that checks whether an expected number appears in an agent answer). It had no test.

## Attempt 1: rejected
Prompt: "Add one test file for the function has_number... Follow AGENTS.md. Do not commit."

- OpenCode never opened the function. It assumed `has_number(text)` means "does the text contain a digit" and wrote six
  one-argument cases (`has_number('abc123')`).
- The real signature is `has_number(answer, value)`. All 6 tests failed with `TypeError: missing 1 required positional argument`.
- It also ran the tests with the system Python, which has no project dependencies, and left a lint error.

**Decision: rejected.** The file was deleted.

## What was changed because of it
`AGENTS.md` now tells coding agents to use `.\.venv\Scripts\python.exe` and to read a function's signature and docstring
before writing tests for it.

## Attempt 2: corrected, then accepted
The prompt now gave the signature and two example calls. This time OpenCode read the function first and understood it. Review
of its file found two problems:

1. **Syntax error:** `test_has_number():` had no `def`, so pytest could not import the file.
2. **A wrong assertion:** `has_number('123.456.789', 123456789) is True`. The function does not understand numbers written with
   dots as thousands separators; it returns `False`, so the test would have failed.

It also tried `python -m venv .venv` while looking for the right Python. That was checked: the environment's packages still
import, nothing was lost.

**Accepted with corrections.** The reviewer kept OpenCode's cases (thousands commas and decimals, a wrong number gives False,
a decimal, text without numbers, a large whole number), put each in its own named test, added a case for `1,304,000`, and
removed the wrong assertion. Result: 6 tests pass (`python -m pytest tests/test_eval_helpers.py`), `ruff` is clean, and the
full suite still passes.

**Lesson.** A small local model followed the instructions but did not check them against the code. Review caught what the
model did not: a test that never ran and a test that asserted a guess.
