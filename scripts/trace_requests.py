"""Run the 5 assignment requests through the agent and tally model calls, tool calls, tokens and time.

Run: python -m scripts.trace_requests [--out evaluation/results/trace_runs.json]
With LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY in .env the same runs also appear as traces in Langfuse.
The numbers come from nexora.observability.RunStats, which counts exactly what Langfuse records.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from agent_langgraph import run, warm_up

from nexora import observability

REQUESTS = [
    "What is our company's annual leave policy?",
    "How much money did we spend this month?",
    "Find unused subscriptions, analyse their costs and recommend which ones we should cancel.",
    "Prepare a monthly business performance report using our financial data and project updates.",
    "Check our project updates, identify delayed tasks and suggest what we should do next.",
]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="evaluation/results/trace_runs.json")
    parser.add_argument("--cold", action="store_true", help="skip the warm-up (measures the first-call cost)")
    args = parser.parse_args()
    if not args.cold:
        warm_up()
    rows = []
    for i, request in enumerate(REQUESTS, 1):
        out = run(request)
        s = out["stats"]
        rows.append({"n": i, "request": request, "plan_source": out["plan_source"],
                     "plan": [step["tool"] for step in out["plan"]], "answer_source": out["answer_source"],
                     "answer": out["answer"], **s, "events": out["trace_events"], "trace": out["trace"]})
        print(f"[{i}/5] model calls {s['model_calls']}, tool calls {s['tool_calls']}, tokens {s['total_tokens']}, "
              f"{s['total_seconds']}s  plan={out['plan_source']} answer={out['answer_source']}", flush=True)
    observability.flush()
    Path(args.out).write_text(json.dumps(rows, indent=2, default=str), encoding="utf-8")
    print(f"langfuse={'on' if observability.langfuse_enabled() else 'off (no keys)'}; wrote {args.out}")


if __name__ == "__main__":
    main()
