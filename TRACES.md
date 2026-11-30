# Traces: the 5 requests (S6-S7: Langfuse tracing)

Model `llama3.2:3b` through Ollama on a laptop, so there is no money cost; tokens and time are what is measured.
Every model call, tool call, token count and duration is recorded by `src/nexora/observability.py`. When
`LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` are in `.env` (never committed; see `.env.example`), the same events
are sent to Langfuse as one trace per request: a span per graph step (`planner`, `executor`, `writer`), a span per
tool (`tool:<name>`) and a generation per model call with its input, output and token usage.
Reproduce the table: `python -m scripts.trace_requests` (raw data in `evaluation/results/trace_runs*.json`).

> **Status of the Langfuse side:** the "after" table was recorded with Langfuse keys configured, so the same five
> runs are also in Langfuse Cloud (project "My Project", one `nexora-agent` trace per request, with a span per step and a
> generation per model call). The local tally and Langfuse show the same counts. Langfuse SDK v3 silently lost the data on the
> current cloud, so v5 or newer is required (`requirements.txt`).

## Before the fix (first run, cold start)

| # | Request | Model calls | Tool calls | Tokens (in / out / total) | Time | Plan | Tools called |
|---|---|---|---|---|---|---|---|
| 1 | Annual leave policy | 3 | 1 | 1,385 / 96 / 1,481 | 83.08 s | llm | search_company_knowledge |
| 2 | Money spent this month | 2 | 1 | 772 / 37 / 809 | 0.88 s | llm | get_financial_summary |
| 3 | Unused subscriptions + recommendation | 2 | 1 | 721 / 130 / 851 | 2.33 s | llm | get_subscription_usage |
| 4 | Monthly performance report | 2 | 1 | 552 / 53 / 605 | 1.24 s | default | search_company_knowledge |
| 5 | Delayed tasks + next steps | 2 | 1 | 1,367 / 401 / 1,768 | 6.0 s | llm | get_project_tasks |
| | **Total** | **11** | **5** | | **93.5 s** | | |

## After the fix

| # | Request | Model calls | Tool calls | Tokens (in / out / total) | Time | Plan | Tools called |
|---|---|---|---|---|---|---|---|
| 1 | Annual leave policy | 3 | 1 | 1,472 / 84 / 1,556 | 2.03 s | llm | search_company_knowledge |
| 2 | Money spent this month | 2 | 1 | 1,004 / 51 / 1,055 | 0.68 s | llm | get_financial_summary |
| 3 | Unused subscriptions + recommendation | 2 | 1 | 808 / 170 / 978 | 2.03 s | llm | get_subscription_usage |
| 4 | Monthly performance report | 2 | 2 | 1,881 / 276 / 2,157 | 2.95 s | llm | get_financial_summary, get_project_tasks |
| 5 | Delayed tasks + next steps | 2 | 1 | 1,454 / 371 / 1,825 | 3.89 s | llm | get_project_tasks |
| | **Total** | **11** | **6** | **7,571** | **11.6 s** | | |

## What the traces showed, and what was fixed

**Failure: request 4 answered "not found" (fixed).** The trace for request 4 showed `plan: default`, a single
`search_company_knowledge` call and the answer "the requested information could not be found in the company documents".
Cause: I had just added the write tool `generate_business_report`. Its name matched the request ("business ... report"),
the 3B model picked it and wrote `report_type: "monthly"`, which pydantic correctly rejected. The rejected plan then fell
back to a document search, which cannot answer a report request. Three fixes:

1. **Write tools are only offered when the user asks to save or store something** (`allowed_tools`, enforced in code,
   not only in the prompt). A "prepare a report" request can no longer reach the write tool.
2. **The fallback plan uses the keyword router** instead of always searching the documents (`default_plan`): reports
   fall back to `get_financial_summary` (+ `get_project_tasks`), subscription questions to `get_subscription_usage`.
3. A planner example for "report on income, expenses and task progress" was added.

After the fix request 4 plans with the model and calls both tools (table above).

**Wasted step: 73 of the first 83 seconds (fixed).** In the cold run, request 1 spent 73.4 s inside the single
`search_company_knowledge` call, loading the embedding model and the reranker for the first time. The API already
warms these up in a background thread; the agent did not. `warm_up()` now loads them once before the first request, and
request 1 dropped from 83.1 s to about 2.5 s. This is a one-time cost, not a per-request cost; `--cold` measures it.

**Also found while testing the write tool.** A request such as "Generate and save a monthly financial report" could not be
planned by the model, fell back to read tools, and the answer never said the report was not saved. Now a save request is
recognised by rules, the write step is added to the plan, it stops at the approval gate (`pending_approval`, nothing is
written), and code appends a fixed "NOT DONE ... waiting for a person's approval" sentence to the answer.

## Later fixes (after the first version of this file)

- **Wasted step in request 3 (fixed).** The planner added `get_financial_summary` to "analyse their costs", one extra
  tool call and about 370 more tokens, and the answer never used it. A rule now drops the financial tool from a subscription
  question that has no money words (`refine_plan`). Request 3 is down to 1 tool call and 978 tokens.
- **A month or year the data does not have (fixed).** "Report on September 1999" used to return the latest month. The agent now
  answers such money questions by rules ("I have no data for September 1999..."), with no model call, and a named month that
  exists ("September 2026") is passed to the financial tool.
- **A correct number under the wrong label (fixed for cost increases).** Request 4 once wrote "Contractors: 4,800 EUR (from
  5,700 EUR)" when the data said Contractors rose from 5,700 to 10,500 EUR. The tool now returns a finished sentence for each
  increase and the writer copies it. The general weakness of the number check remains.

## Open observations (not fixed)

- **Requests 1 and 2 use 3 and 2 model calls.** Request 1 words the answer twice: `search_company_knowledge` already
  returns a cited answer, then the writer rewrites it. Skipping the writer for knowledge answers would save a call and keep
  the citations exact, but it was left as it is to keep the change small.
- Request 5 is the slowest (about 4 s) because it writes the longest answer (about 370 output tokens).
