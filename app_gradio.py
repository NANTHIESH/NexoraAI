"""Gradio interface for the Nexora agent (Session 10).

Run:  python app_gradio.py          (http://127.0.0.1:7860, this computer only)

* Ask a question. The agent plans, calls its tools and answers; the panel shows the plan and the cost of the task
  (model calls, tool calls, tokens, seconds, money: 0, the model is local).
* If a request would change stored data (saving a report), the agent stops and the app shows **Approve** and
  **Reject**. Nothing is saved until a person presses Approve.
* Set GRADIO_USER and GRADIO_PASSWORD in .env to require a login. Without them the app only listens on 127.0.0.1.
"""

from __future__ import annotations

import os

import agent_langgraph as agent
import gradio as gr
from dotenv import load_dotenv

from nexora import observability
from nexora.config import PROJECT_ROOT

load_dotenv(PROJECT_ROOT / ".env")

EXAMPLES = ["What is our company's annual leave policy?",
            "How much money did we spend this month?",
            "Find unused subscriptions, analyse their costs and recommend which ones we should cancel.",
            "Prepare a monthly business performance report using our financial data and project updates.",
            "Check our project updates, identify delayed tasks and suggest what we should do next.",
            "Generate and save a monthly financial report."]


def _details(out: dict) -> dict:
    """Plan and cost of one task, shown next to the answer."""
    s = out["stats"]
    return {"plan": [f"{step['tool']}({step['args']})" for step in out["plan"]],
            "plan_source": out["plan_source"], "answer_source": out["answer_source"],
            "model": agent._llm.model, "fallback_calls_since_start": agent._llm.fallback_calls,
            "model_calls": s["model_calls"], "tool_calls": s["tool_calls"], "tokens": s["total_tokens"],
            "seconds": s["total_seconds"], "cost_eur": 0.0,
            "tracing": "Langfuse" if observability.langfuse_enabled() else "local tally only"}


def _pending(out: dict) -> bool:
    return any(isinstance(r["output"], dict) and r["output"].get("status") == "pending_approval"
               for r in out["results"])


def ask(request: str):
    """Run the agent without approval. Returns answer, details, the saved request and the approval row."""
    request = (request or "").strip()
    if len(request) < 3:
        return "Please type a question.", {}, "", gr.update(visible=False)
    try:
        out = agent.run(request, approved=False)
    except Exception as exc:  # noqa: BLE001 - show a readable message instead of a stack trace
        return f"The agent could not run: {type(exc).__name__}: {exc}", {}, "", gr.update(visible=False)
    return out["answer"], _details(out), request, gr.update(visible=_pending(out))


def decide(request: str, approve: bool):
    """A person pressed Approve or Reject on the waiting action."""
    if not approve:
        return "Rejected by a person. Nothing was saved.", {}, gr.update(visible=False)
    out = agent.run(request, approved=True)
    return out["answer"], _details(out), gr.update(visible=False)


def build() -> gr.Blocks:
    with gr.Blocks(title="Nexora AI agent") as demo:
        gr.Markdown("# Nexora AI agent\nA local assistant. It answers from company documents and data, and "
                    "only recommends: saving a report needs your approval.")
        request = gr.Textbox(label="Your request", lines=2, placeholder="Ask about rules, spending, "
                             "subscriptions or project tasks")
        with gr.Row():
            send = gr.Button("Ask", variant="primary")
            gr.ClearButton([request], value="Clear")
        gr.Examples(EXAMPLES, inputs=request)
        answer = gr.Markdown(label="Answer")
        details = gr.JSON(label="Plan and cost of this task")
        pending_request = gr.State("")
        with gr.Row(visible=False) as approval:
            approve = gr.Button("Approve and run", variant="primary")
            reject = gr.Button("Reject")
        send.click(ask, request, [answer, details, pending_request, approval])
        request.submit(ask, request, [answer, details, pending_request, approval])
        approve.click(lambda r: decide(r, True), pending_request, [answer, details, approval])
        reject.click(lambda r: decide(r, False), pending_request, [answer, details, approval])
    return demo


if __name__ == "__main__":
    user, password = os.environ.get("GRADIO_USER"), os.environ.get("GRADIO_PASSWORD")
    agent.warm_up()  # the first question should not pay for loading the models
    build().launch(server_name="127.0.0.1", server_port=int(os.environ.get("GRADIO_PORT", "7860")),
                   auth=(user, password) if user and password else None)
