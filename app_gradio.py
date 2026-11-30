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
from html import escape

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


EXAMPLE_LABELS = ["Leave policy", "Spending this month", "Unused subscriptions", "Performance report",
                  "Delayed tasks", "Save a report (needs approval)"]

HEADER = """
<div class="nx-header">
  <div class="nx-title">Nexora AI agent</div>
  <div class="nx-sub">Answers from company documents and data. Saving a report needs your approval.</div>
  <div class="nx-chips"><span>Local model</span><span>4 read tools</span><span>1 write tool</span>
  <span>Human approval</span></div>
</div>
"""

APPROVAL_NOTE = """<div class="nx-warn"><b>Approval needed.</b> This action changes stored data.
Nothing is saved until you approve.</div>"""

CSS = """
.gradio-container {max-width: 1150px !important; margin: 0 auto !important;}
.nx-header {background: linear-gradient(120deg, #1e2140, #3b3f8f); border-radius: 16px; padding: 24px 28px;}
.nx-header * {color: #fff !important;}
.nx-title {font-size: 28px; font-weight: 700;}
.nx-sub {opacity: .85; margin-top: 4px;}
.nx-chips {display: flex; flex-wrap: wrap; gap: 8px; margin-top: 14px;}
.nx-chips span {background: rgba(255,255,255,.14); border-radius: 999px; padding: 4px 12px; font-size: 13px;}
.nx-answer {border: 1px solid var(--border-color-primary); border-radius: 14px; padding: 18px 22px;
  min-height: 190px; background: var(--block-background-fill);}
.nx-cards {display: grid; grid-template-columns: repeat(auto-fit, minmax(110px, 1fr)); gap: 10px;}
.nx-card {border: 1px solid var(--border-color-primary); border-radius: 12px; padding: 10px 12px;
  background: var(--block-background-fill);}
.nx-card b {display: block; font-size: 20px;}
.nx-card small {opacity: .7;}
.nx-tools {margin-top: 10px; display: flex; flex-wrap: wrap; gap: 8px; align-items: center;}
.nx-tools code {border-radius: 999px; padding: 4px 12px;}
.nx-warn {border-left: 5px solid #d97706; background: rgba(217,119,6,.12); border-radius: 10px; padding: 12px 16px;}
"""


def _cards(details: dict | None) -> str:
    """The tools used and the cost of the task as small cards."""
    if not details:
        return ""
    values = (("Time", f"{details['seconds']} s"), ("Tokens", f"{details['tokens']:,}"),
              ("Model calls", details["model_calls"]), ("Tool calls", details["tool_calls"]),
              ("Cost", f"{details['cost_eur']:.2f} EUR"))
    cards = "".join(f'<div class="nx-card"><small>{name}</small><b>{value}</b></div>' for name, value in values)
    tools = "".join(f"<code>{escape(step.split('(')[0])}</code>" for step in details["plan"])
    return f'<div class="nx-cards">{cards}</div><div class="nx-tools"><b>Tools used:</b> {tools or "none"}</div>'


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
        gr.HTML(HEADER)
        with gr.Row(equal_height=False):
            with gr.Column(scale=2, min_width=320):
                request = gr.Textbox(label="Your request", lines=3, placeholder="Ask about rules, spending, "
                                     "subscriptions or project tasks")
                with gr.Row():
                    gr.ClearButton([request], value="Clear")
                    send = gr.Button("Ask the agent", variant="primary")
                gr.Examples(EXAMPLES, inputs=request, label="Try one", example_labels=EXAMPLE_LABELS)
            with gr.Column(scale=3, min_width=420):
                answer = gr.Markdown("*The answer will appear here.*", elem_classes="nx-answer")
                with gr.Column(visible=False) as approval:
                    gr.HTML(APPROVAL_NOTE)
                    with gr.Row():
                        reject = gr.Button("Reject", variant="stop")
                        approve = gr.Button("Approve and run", variant="primary")
                cards = gr.HTML()
                with gr.Accordion("Full plan and cost details", open=False):
                    details = gr.JSON(show_label=False)
        pending_request = gr.State("")
        send.click(ask, request, [answer, details, pending_request, approval])
        request.submit(ask, request, [answer, details, pending_request, approval])
        approve.click(lambda r: decide(r, True), pending_request, [answer, details, approval])
        reject.click(lambda r: decide(r, False), pending_request, [answer, details, approval])
        details.change(_cards, details, cards)
    return demo


if __name__ == "__main__":
    user, password = os.environ.get("GRADIO_USER"), os.environ.get("GRADIO_PASSWORD")
    agent.warm_up()  # the first question should not pay for loading the models
    build().launch(server_name="127.0.0.1", server_port=int(os.environ.get("GRADIO_PORT", "7860")),
                   auth=(user, password) if user and password else None,
                   theme=gr.themes.Soft(primary_hue="indigo", neutral_hue="slate"), css=CSS)
