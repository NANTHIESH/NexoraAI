"""Cost and latency per task, and the fallback model (Session 10).

Runs the 5 requests ``--runs`` times in each scenario and writes evaluation/results/production_agent.json:

* ``main``: the configured model (``llm.model``).
* ``main_missing``: the main model is not installed, so every call must fall back to ``llm.fallback_model``.
* ``fallback_only``: the fallback model used directly (what quality do users get while it is in charge?).

Cost: the model is local, so money cost is 0. ``--price-per-1m-tokens`` (EUR) estimates what the same tokens would
cost on a hosted model; the default 0 means "no estimate", and nothing is invented.

Run: python -m scripts.measure_production [--runs 3] [--price-per-1m-tokens 0]
"""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path

import agent_langgraph as agent

from scripts.trace_requests import REQUESTS

OUT = Path("evaluation/results/production_agent.json")


def percentile(values: list[float], q: float) -> float:
    """Nearest-rank percentile (values need not be sorted)."""
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, round(q * len(ordered) + 0.5) - 1))]


def run_scenario(name: str, runs: int, price: float) -> dict:
    llm, main, fallback = agent._llm, agent._llm.model, agent._llm.fallback_model
    if name == "main_missing":
        llm.model = "does-not-exist:3b"
    elif name == "fallback_only":
        llm.model, llm.fallback_model = fallback, None
    llm.fallback_calls = 0
    try:
        tasks = []
        for request in REQUESTS:
            seconds, tokens, answers = [], [], []
            for _ in range(runs):
                out = agent.run(request)
                seconds.append(out["stats"]["total_seconds"])
                tokens.append(out["stats"]["total_tokens"])
                answers.append(out["answer_source"])
            tasks.append({"request": request, "mean_seconds": round(statistics.mean(seconds), 2),
                          "p50_seconds": round(percentile(seconds, 0.5), 2),
                          "p95_seconds": round(percentile(seconds, 0.95), 2),
                          "mean_tokens": round(statistics.mean(tokens)),
                          "cost_eur": round(statistics.mean(tokens) * price / 1_000_000, 6),
                          "answers_from_model": sum(a == "llm" for a in answers), "runs": runs})
        return {"model": llm.model, "fallback_calls": llm.fallback_calls, "tasks": tasks,
                "all_seconds_p50": round(percentile([t["p50_seconds"] for t in tasks], 0.5), 2),
                "all_seconds_p95": round(max(t["p95_seconds"] for t in tasks), 2),
                "mean_tokens_per_task": round(statistics.mean(t["mean_tokens"] for t in tasks))}
    finally:
        llm.model, llm.fallback_model = main, fallback


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--price-per-1m-tokens", type=float, default=0.0)
    args = parser.parse_args()
    if not agent._llm.fallback_model:
        raise SystemExit("Set llm.fallback_model in config.yaml first.")
    agent.warm_up()
    result = {"main_model": agent._llm.model, "fallback_model": agent._llm.fallback_model,
              "price_eur_per_1m_tokens": args.price_per_1m_tokens, "scenarios": {}}
    for name in ("main", "main_missing", "fallback_only"):
        result["scenarios"][name] = run_scenario(name, args.runs, args.price_per_1m_tokens)
        s = result["scenarios"][name]
        print(f"{name:14} model={s['model']:18} p50 {s['all_seconds_p50']}s  worst p95 {s['all_seconds_p95']}s  "
              f"{s['mean_tokens_per_task']} tokens/task  fallback calls {s['fallback_calls']}", flush=True)
    OUT.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
