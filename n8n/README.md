# n8n workflow: save a report, with human approval (Session 7)

`nexora-report-approval.workflow.json` is one workflow of the project. In n8n: **Workflows > Import from file**.

```
Start -> Config -> Login -> Ask agent (no approval) -> Write waiting? --yes--> Human approval -> Approved? --yes--> Run with approval
                                                          \--no--> Read-only answer                        \--no--> Rejected: nothing saved
```

1. **Login** calls `POST /login` and gets a token. The password comes from the `password` field of the **Config** node.
   The file only holds a placeholder: after importing, open **Config** and type the demo password (`NEXORA_DEMO_PASSWORD`
   in your `.env`). Do not export and commit the workflow after typing it. (n8n blocks `$env` variables by default,
   so an environment variable would arrive empty.)
2. **Ask agent (no approval)** calls `POST /agent/run` with `approved: false`. The agent plans, and the write tool
   `generate_business_report` stops at `pending_approval`: nothing is saved.
3. **Write waiting?** checks `pending_approval`. A read-only request (for example "How much did we spend this month?")
   goes straight to **Read-only answer**.
4. **Human approval** is a Wait node in *form* mode: n8n shows a form with the agent's message and an Approve / Reject
   dropdown, and the run pauses until someone answers.
5. **Run with approval** repeats the call with `approved: true` only after "Approve". The result contains `saved_report_id`.
   Rejecting ends the run and nothing is written.

Settings: change `api_base`, `employee_id` and `request` in the **Config** node. The user must have the `owner` or
`ops_manager` role (the endpoint returns 403 for others). Every call is written to the audit log
(`agent_run`, `agent_run_approved`).

Start the API from the repository root so it can import the agent: `python -m uvicorn nexora.api.main:app --port 8000`.
If n8n runs in Docker, use `http://host.docker.internal:8000` as `api_base`.

If Login says "The service refused the connection", use `http://127.0.0.1:8000` (not `localhost`) as `api_base`: n8n resolves
`localhost` to the IPv6 address `::1`, and the API only listens on the IPv4 address 127.0.0.1.

**How to approve while the workflow runs.** After **Execute workflow**, the run stops at **Human approval** and waits.
The node **Show approval link** (just before it) has already run: open it and copy `approval_link` into a browser tab.
The form opens; choose Approve or Reject and submit, and the workflow continues.
