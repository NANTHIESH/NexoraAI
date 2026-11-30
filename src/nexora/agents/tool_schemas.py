"""Tool schemas (Session 2): one pydantic model per tool for its arguments and its output.

The models are the single source of truth. The agent validates every planned call against the
argument model and every tool result against the output model, and ``python -m scripts.export_tool_schemas``
writes the JSON schemas to ``docs/tool-schemas.json``.

Each tool is marked ``read`` or ``write``. A write tool changes stored data, so the agent never runs it
without an explicit approval (see ``agent_langgraph.executor``).
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

Period = Literal["weekly", "monthly", "yearly"]
TaskStatus = Literal["overdue", "blocked", "done", "in_progress", "todo", "all"]


# --------------------------------------------------------------------------- arguments
class SearchCompanyKnowledgeArgs(BaseModel):
    """Ask the company documents (leave, remote work, expenses, security...)."""

    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=3, max_length=500, description="The question to look up in the company documents.")


class SubscriptionUsageArgs(BaseModel):
    """Software subscriptions: cost, seats, latest usage, unused flags."""

    model_config = ConfigDict(extra="forbid")
    time_period: Literal["monthly", "yearly"] = Field(default="monthly", description="Period the cost is reported for.")
    subscription_name: str | None = Field(default=None, max_length=100,
                                          description="One tool, e.g. 'Slack'. Leave empty for all subscriptions.")
    unused_only: bool = Field(default=False, description="Only subscriptions the detectors flag as unused.")


class FinancialSummaryArgs(BaseModel):
    """Income, expenses and net result for the latest week, month or year of data."""

    model_config = ConfigDict(extra="forbid")
    period: Period = Field(default="monthly", description="weekly, monthly or yearly.")
    month: str | None = Field(default=None, pattern=r"^(19|20)\d\d-(0[1-9]|1[0-2])$",
                              description="One month as YYYY-MM (for example 2026-09). Leave empty for the latest.")


class ProjectTasksArgs(BaseModel):
    """Project tasks filtered by status."""

    model_config = ConfigDict(extra="forbid")
    status: TaskStatus = Field(default="overdue", description="Which tasks to list.")
    project: str | None = Field(default=None, max_length=100, description="Optional project name.")


class BusinessReportArgs(BaseModel):
    """Generate AND SAVE a business report (write tool: needs approval)."""

    model_config = ConfigDict(extra="forbid")
    report_type: Literal["financial", "project", "business_performance"] = Field(
        description="financial = money only, project = tasks only, business_performance = both.")
    time_period: Period = Field(description="weekly, monthly or yearly.")
    include_recommendations: bool = Field(default=False, description="Add the subscription savings recommendations.")


# --------------------------------------------------------------------------- outputs
class _Output(BaseModel):
    """Outputs may carry extra fields; the ones declared below are the ones the agent relies on."""

    model_config = ConfigDict(extra="allow")


class KnowledgeOutput(_Output):
    answer: str
    refused: bool
    citations: list[str] = Field(default_factory=list)


class SubscriptionRow(_Output):
    subscription: str
    cost_eur: float
    seats: int
    active_users_latest_month: int | None
    flagged_unused: bool


class SubscriptionUsageOutput(_Output):
    time_period: Literal["monthly", "yearly"]
    count: int
    total_cost_eur: float
    subscriptions: list[SubscriptionRow]
    estimated_monthly_saving_if_unused_cancelled_eur: float


class FinancialSummaryOutput(_Output):
    period: Period
    income_eur: float
    expenses_eur: float
    net_eur: float
    top_expense_categories_eur: dict[str, float]


class ProjectTasksOutput(_Output):
    status: str
    count: int
    tasks: list[dict[str, Any]]


class BusinessReportOutput(_Output):
    status: Literal["saved", "pending_approval"]
    report_id: int | None = None
    summary: str


class ToolError(_Output):
    """What every tool returns instead of raising."""

    error: str


# --------------------------------------------------------------------------- registry
class ToolSpec(BaseModel):
    """Name, description, access level and models of one tool."""

    model_config = ConfigDict(arbitrary_types_allowed=True)
    name: str
    description: str
    access: Literal["read", "write"]
    args: type[BaseModel]
    output: type[BaseModel]


SPECS: dict[str, ToolSpec] = {s.name: s for s in (
    ToolSpec(name="search_company_knowledge", access="read", args=SearchCompanyKnowledgeArgs, output=KnowledgeOutput,
             description="Answer a question about company policy from the company documents, with citations "
                         "(leave, remote work, expenses, security, deployment, payroll...)."),
    ToolSpec(name="get_subscription_usage", access="read", args=SubscriptionUsageArgs, output=SubscriptionUsageOutput,
             description="Software subscriptions: cost, seats, usage, which are unused, savings if unused ones "
                         "are cancelled."),
    ToolSpec(name="get_financial_summary", access="read", args=FinancialSummaryArgs, output=FinancialSummaryOutput,
             description="Money: income, total spending/expenses, net result, top spending categories."),
    ToolSpec(name="get_project_tasks", access="read", args=ProjectTasksArgs, output=ProjectTasksOutput,
             description="Project tasks and updates by status: overdue, blocked, done, in_progress, todo or all."),
    ToolSpec(name="generate_business_report", access="write", args=BusinessReportArgs, output=BusinessReportOutput,
             description="SAVE a business report to the database. Use only when the user explicitly asks to "
                         "save or store a report. Requires approval before it runs."),
)}


def validate_args(tool: str, raw: Any) -> dict[str, Any] | None:
    """Arguments checked against the tool's model, or ``None`` if the tool is unknown or the arguments are unusable.

    Unknown keys and invalid values are dropped one at a time (a small model often adds a stray argument);
    the call is kept only if what remains is valid.
    """
    spec = SPECS.get(tool)
    if spec is None:
        return None
    fields = spec.args.model_fields
    args = {k: v for k, v in (raw.items() if isinstance(raw, dict) else []) if k in fields and v is not None}
    for _ in range(len(fields) + 1):
        try:
            return spec.args.model_validate(args).model_dump(exclude_none=True)
        except ValidationError as exc:
            bad = {e["loc"][0] for e in exc.errors() if e["loc"] and e["type"] != "missing"}
            if not bad:
                return None  # a required argument is missing
            args = {k: v for k, v in args.items() if k not in bad}
    return None


def validate_output(tool: str, output: Any) -> tuple[bool, str | None]:
    """(ok, problem). A tool error dict counts as valid: it is the declared way to fail."""
    if isinstance(output, dict) and "error" in output:
        return True, None
    try:
        SPECS[tool].output.model_validate(output)
    except ValidationError as exc:
        return False, "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:3])
    return True, None


def json_schemas() -> list[dict[str, Any]]:
    """Every tool as a JSON-schema document (what is sent to a model, or published as the tool contract)."""
    return [{"name": s.name, "description": s.description, "type": s.access,
             "parameters": s.args.model_json_schema(), "output": s.output.model_json_schema()}
            for s in SPECS.values()]
