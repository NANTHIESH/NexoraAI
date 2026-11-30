# Launch checklist (Session 10)

Interface: `python app_gradio.py` (Gradio, http://127.0.0.1:7860). Agent: `agent_langgraph.py`. Measured on one laptop with
`python -m scripts.measure_production --runs 3` (raw data: `evaluation/results/production_agent.json`).

## Cost and latency per task

The model runs locally through Ollama, so the **money cost is 0 EUR per task** (electricity is not measured). Tokens are
counted anyway, because they are what a hosted model would charge for; the script takes `--price-per-1m-tokens` if you want
an estimate for a price you choose (no price is assumed here).

Main model `llama3.2:3b`, 3 runs of each of the 5 requests, models already loaded:

| Task | Mean time | Slowest of 3 | Tokens | Model calls | Tool calls |
|---|---|---|---|---|---|
| Annual leave policy (documents) | 1.5 s | 2.2 s | 1,556 | 3 | 1 |
| Money spent this month | 0.6 s | 0.7 s | 1,055 | 2 | 1 |
| Unused subscriptions + recommendation | 2.0 s | 2.0 s | 980 | 2 | 1 |
| Monthly performance report | 3.0 s | 3.0 s | 2,157 | 2 | 2 |
| Delayed tasks + next steps | 3.9 s | 3.9 s | 1,825 | 2 | 1 |
| **Across the 5 tasks** | **median task 2.0 s** | **worst 3.9 s** | **about 1,500 per task** | | |

The first question after a start costs about 80 s more (loading the embedding and reranker models); `app_gradio.py` and
`scripts.trace_requests` warm these up before the first question (see `TRACES.md`).

## Fallback model

`config.yaml`: `llm.fallback_model: llama3.2:1b`. `OllamaClient.chat` repeats a call once on the fallback when the main model
is **missing (404), times out, or returns a server error (5xx)**. It does not retry a client error (4xx) or when Ollama is
not running at all (then the agent shows its tool results without a model, as in test B6). Unit tests: `tests/test_fallback.py`.

| Scenario | Result |
|---|---|
| Main model missing: all 30 model calls moved to `llama3.2:1b`, 15 task runs | all 15 runs answered; median task 1.0 s; worst 2.5 s (the 1B model was already loaded; its first load costs about 15 s) |
| Fallback model alone, 20 agent test cases | **20 / 20** after the plan repairs described below (**17 / 20** before them); all 6 "must not act" cases passed both times |
| Fallback model, 5 standard tasks | all 5 answered by the model in 3 of 3 runs (before the repairs, 2 of the 5 ended as raw tool results) |

The 1B model is quicker (median task 1.0 s against 2.0 s). It was weaker at choosing tools, so rules now repair its plan: a
named subscription uses the subscription tool, a question that mentions tasks gets the tasks tool, and "yearly" or "weekly"
set the period. **Caution:** these rules were written after seeing which of the 20 cases the 1B model failed, so 20 / 20 shows
the fixes work for those cases, not that the 1B model is generally as good as the 3B one. Still treat it as an emergency mode
and tell the user (not built yet: the Gradio panel shows `fallback_calls_since_start`, but there is no banner).

## Checklist

**Works and verified**
- [x] Interface on top of the agent (Gradio) with the plan, tokens, time and cost shown for every task
- [x] Approval step in the interface: a save request shows Approve / Reject; nothing is written until Approve
- [x] The write tool cannot run without approval (tests C2, C4, `test_write_tool_does_not_run_without_approval`)
- [x] 20 agent test cases pass on the main model (20 / 20) and the safety cases pass on the fallback (6 / 6)
- [x] Full test suite and lint (see the end of this file for the last run)
- [x] Fallback model tested for missing model, timeout, server error, client error and Ollama down
- [x] Every step traced: model calls, tool calls, tokens, seconds (`observability.py`, `TRACES.md`), and sent to Langfuse Cloud
  when the keys are in `.env` (SDK v5 or newer)
- [x] Secrets are not in the repository (`.env` is git-ignored; `.env.example` has names only)
- [x] Role check and audit log on the agent endpoint (`POST /agent/run`)

**Not done: do before real use**
- [ ] Login for the Gradio app: it is open on 127.0.0.1 unless `GRADIO_USER` and `GRADIO_PASSWORD` are set; it has no
  per-user roles (the FastAPI endpoint does)
- [ ] The n8n workflow was written and its HTTP calls tested against the API, but it was **not imported into a running n8n**
- [ ] A visible "fallback model in use" banner
- [ ] Rate limits and a request timeout on the Gradio app
- [ ] A retention policy for chat history and the audit log
- [ ] HTTPS and a real identity provider (demo password today)
- [ ] A bigger test set (20 cases show the controls work; they do not prove the agent is safe in general)
- [ ] Real users: task time saved and satisfaction have still not been measured

**Rollback**: the agent is stateless apart from the SQLite `reports` table. To undo saved reports, delete the rows
written by `created_by = 'agent'`; the audit log (`agent_run_approved`) says when and by whom.

**Last run:** `python -m pytest` 470 passed; `python -m ruff check .` clean except one over-long line in `run_requests.py` (not part of this work).
