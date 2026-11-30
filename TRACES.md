# Traces: the 5 requests (S6-S7: Langfuse tracing)

Model `llama3.2:3b` through Ollama on a laptop, so there is no money cost; tokens and time are what is measured.
Every model call, tool call, token count and duration is recorded by `src/nexora/observability.py`. When
`LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` are in `.env` (never committed; see `.env.example`), the same events
are sent to Langfuse as one trace per request: a span per graph step (`planner`, `executor`, `writer`), a span per
tool (`tool:<name>`) and a generation per model call with its input, output and token usage.
Reproduce the table: `python -m scripts.trace_requests` (raw data in `evaluation/results/trace_runs*.json`).

> **Status of the Langfuse side:** the tables below were counted by the local tally. The same five requests were then
> re-run with Langfuse keys configured (`evaluation/results/trace_runs_langfuse.json`: 11 model calls, 7 tool calls,
> 7,329 tokens, the same counts) and the traces were received by Langfuse Cloud (project "My Project", one
> `nexora-agent` trace per request). Langfuse SDK v3 silently lost the data on the current cloud, so v5 or newer is
> required (`requirements.txt`).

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
| 1 | Annual leave policy | 3 | 1 | 1,406 / 96 / 1,502 | 2.55 s | llm | search_company_knowledge |
| 2 | Money spent this month | 2 | 1 | 793 / 36 / 829 | 0.85 s | llm | get_financial_summary |
| 3 | Unused subscriptions + recommendation | 2 | 2 | 1,037 / 182 / 1,219 | 3.19 s | llm | get_subscription_usage, get_financial_summary |
| 4 | Monthly performance report | 2 | 2 | 1,670 / 320 / 1,990 | 5.89 s | llm | get_financial_summary, get_project_tasks |
| 5 | Delayed tasks + next steps | 2 | 1 | 1,388 / 401 / 1,789 | 7.07 s | llm | get_project_tasks |
| | **Total** | **11** | **7** | **7,329** | **19.6 s** | | |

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

## Open observations (not fixed)

- **Request 3 calls `get_financial_summary` as well as `get_subscription_usage`** (one extra tool call and about 370 more
  tokens). The answer does not use it. The planner may be reading "analyse their costs" as a money question. It was
  not there in the first run; since then the planner prompt gained a report example and the write tool was removed from
  its catalog. Rewording the example did not remove the extra call, but the cause has not been isolated (removing the
  example entirely was not tried).
- **Requests 1 and 2 use 3 and 2 model calls.** Request 1 words the answer twice: `search_company_knowledge` already
  returns a cited answer, then the writer rewrites it. Skipping the writer for knowledge answers would save a call and keep
  the citations exact, but it was left as it is to keep the change small.
- Request 5 is the slowest (about 6 to 7 s) because it writes the longest answer (about 400 output tokens).
