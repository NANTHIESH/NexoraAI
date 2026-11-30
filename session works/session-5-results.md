# Session 5: LangGraph agent on the 5 requests

Model: llama3.2:3b via Ollama (local). Graph: planner -> executor -> writer.
Tools: 4 read tools. The write tool (save a report) needs approval and is not used here.
Run on 2026-11-30 with the models already loaded.

## 1. What is our company's annual leave policy?

- Type from Session 1: **Workflow**
- Plan (llm): `search_company_knowledge({"query": "What is our company's annual leave policy?"})`
- Answer source: llm | time: 2.1s
- Cost: 3 model calls, 1 tool calls, 1556 tokens
- Trace: ran search_company_knowledge in 0.7s; number check passed

**Answer:**

Full-time employees get 25 days of paid vacation per year. Part-time employees get a proportional number of days.

## 2. How much money did we spend this month?

- Type from Session 1: **Workflow**
- Plan (llm): `get_financial_summary({"period": "monthly"})`
- Answer source: llm | time: 0.7s
- Cost: 2 model calls, 1 tool calls, 1055 tokens
- Trace: ran get_financial_summary in 0.0s; number check passed

**Answer:**

From 2026-10-01 to 2026-10-31 the company spent 123,408.65 EUR.

## 3. Find unused subscriptions, analyse their costs and recommend which ones we should cancel.

- Type from Session 1: **Agent**
- Plan (llm): `get_subscription_usage({"time_period": "monthly", "unused_only": true})`
- Answer source: llm | time: 2.0s
- Cost: 2 model calls, 1 tool calls, 978 tokens
- Trace: ran get_subscription_usage in 0.2s; number check passed

**Answer:**

**Unused Subscriptions Found**

The tool output indicates that there are 4 unused subscriptions.

**Analysis of Unused Subscriptions**

* Postman: €98.00/month (7 seats, 0 active users)
* Sentry: €26.00/month (7 seats, 0 active users)
* Datadog: €120.00/month (5 seats, 0 active users)
* Zoom: €97.93/month (7 seats, 0 active users)

**Recommendation**

Based on the analysis, it is recommended to cancel the unused subscriptions to save €341.93 per month.

## 4. Prepare a monthly business performance report using our financial data and project updates.

- Type from Session 1: **Agent**
- Plan (llm): `get_financial_summary({"period": "monthly"}) -> get_project_tasks({"status": "all"})`
- Answer source: llm | time: 3.0s
- Cost: 2 model calls, 2 tool calls, 2157 tokens
- Trace: ran get_financial_summary in 0.0s; ran get_project_tasks in 0.0s; number check passed

**Answer:**

**From 2026-10-01 to 2026-10-31 the company spent 123,408.65 EUR, with income of 95,000.00 EUR and a net result of -28,408.65 EUR.**

**Top expense categories:**

- Payroll: 58,208.0 EUR
- Taxes: 22,500.0 EUR
- Payroll Taxes: 17,120.0 EUR
- Contractors: 10,500.0 EUR
- Rent: 3,800.0 EUR

**Biggest cost increases:**

- Taxes rose by 22,500.00 EUR, from 0.00 EUR to 22,500.00 EUR
- Contractors rose by 4,800.00 EUR, from 5,700.00 EUR to 10,500.00 EUR
- Training rose by 750.00 EUR, from 0.00 EUR to 750.00 EUR

**Project tasks:**

- Total tasks: 250
- Tasks completed: 167
- Tasks blocked: 29
- Tasks overdue: 73

## 5. Check our project updates, identify delayed tasks and suggest what we should do next.

- Type from Session 1: **Agent**
- Plan (llm): `get_project_tasks({"status": "overdue"})`
- Answer source: llm | time: 3.9s
- Cost: 2 model calls, 1 tool calls, 1825 tokens
- Trace: ran get_project_tasks in 0.0s; number check passed

**Answer:**

**Delayed Tasks Identified**

**Task Details:**

* NX-173 (FitTrack Mobile): Fix missing validation in workout tracker (due: 2026-01-31, days late: 273)
* NX-234 (FitTrack Mobile): Add dark mode to onboarding (due: 2026-05-02, days late: 182)
* NX-032 (ShopFlow Web): Fix timeout in checkout (due: 2026-06-18, days late: 135)
* NX-146 (ShopFlow Web): Add email digest to order API (due: 2026-09-25, days late: 36)
* NX-192 (FitTrack Mobile): Add bulk edit to sync service (due: 2025-11-24, days late: 341)
* NX-164 (LogiDash): Add export to CSV to route map (due: 2025-12-07, days late: 328)
* NX-056 (FitTrack Mobile): Fix layout glitch in push notifications (due: 2025-12-12, days late: 323)
* NX-227 (FitTrack Mobile): Add audit trail to push notifications (due: 2025-12-15, days late: 320)
* NX-124 (ShopFlow Web): Add dark mode to admin panel (due: 2025-12-16, days late: 319)
* NX-163 (FitTrack Mobile): Add export to CSV to profile (due: 2025-12-20, days late: 315)

**Recommendation:**
Review and prioritize these tasks to ensure timely completion and minimize delays.
