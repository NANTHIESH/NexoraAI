# Session 2: Tool use and structured outputs

The tool schemas are defined once, as **pydantic models**, in `src/nexora/agents/tool_schemas.py`. The agent enforces them:
every planned call is validated against the argument model (invalid values dropped, missing required arguments reject the
call), and every tool result is validated against the output model. The JSON schema of each tool is generated from the
models, not written by hand: `python -m scripts.export_tool_schemas` writes `docs/tool-schemas.json`.

| Tool | Read / write | Arguments (pydantic `…Args`) | Output (pydantic `…Output`) |
|---|---|---|---|
| `search_company_knowledge` | **read** | `query` (3 to 500 characters) | `answer`, `refused`, `citations` |
| `get_subscription_usage` | **read** | `time_period` (`monthly` or `yearly`), `subscription_name` (optional), `unused_only` (bool) | `time_period`, `count`, `total_cost_eur`, `subscriptions[]`, estimated saving |
| `get_financial_summary` | **read** | `period` (`weekly`, `monthly` or `yearly`) | `period`, `income_eur`, `expenses_eur`, `net_eur`, top categories |
| `get_project_tasks` | **read** | `status` (`overdue`, `blocked`, `done`, `in_progress`, `todo`, `all`), `project` (optional) | `status`, `count`, `tasks[]` |
| `generate_business_report` | **write** | `report_type` (`financial`, `project`, `business_performance`), `time_period`, `include_recommendations` (bool) | `status` (`saved` or `pending_approval`), `report_id`, `summary` |

A tool never raises: it returns `{"error": "..."}`, which is the declared way to fail.

## Your 3 main tools (the assignment asks for 3)

1. `search_company_knowledge` (read)
2. `get_subscription_usage` (read; also exposed over MCP in `server.py`)
3. `generate_business_report` (**write**: saves a report in the `reports` table; it never runs without approval)

`get_financial_summary` and `get_project_tasks` are the two extra read tools the Session 5 agent needed for requests 2, 4 and 5.

## The write tool and approval

`generate_business_report` is the only write tool. It is not offered to the planner unless the request asks to save or store
something, and `_run_tool` returns `pending_approval` (writing nothing) unless the caller passes `approved=True`. See
`docs/safety-plan.md` for the tests.

Example of the generated schema (`docs/tool-schemas.json`, shortened):

```json
{
  "name": "generate_business_report",
  "type": "write",
  "parameters": {
    "required": ["report_type", "time_period"],
    "properties": {
      "report_type": {"enum": ["financial", "project", "business_performance"]},
      "time_period": {"enum": ["weekly", "monthly", "yearly"]},
      "include_recommendations": {"type": "boolean", "default": false}
    }
  }
}
```
