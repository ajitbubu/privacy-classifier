# The provider throttled the run

gap T117 (`connectors/budget.py`): a 429 or 503's Retry-After is kept in the store for the
provider scope (Graph by tenant and app, other sources by job name), so every worker waits.

- A wait up to 60 s is slept. A longer one is never slept: the object is recorded
  `failed:throttled` in a plain run (read next run); in a ledger run the task waits in the
  ledger (`not_before_ms`, `tasks.deferrals`) up to 12 times, then is recorded throttled.
- Without a run (Test Connection, sign-in) a wait past 60 s fails at once.

Check:
1. How many objects: `summary.failures.throttled`; ledger: tasks with `deferrals > 0`.
2. Is the scope still blocked: `provider_budgets.blocked_until_ms` (scopes are digests; compare
   times only).
3. Is the job's own `requests_per_minute` too high for the provider, or several jobs sharing one
   tenant at once? Spread schedules, or set `requests_per_minute`.
4. A ledger run whose every task waits keeps its source while any worker runs (gap T127: each
   worker's loop renews its lease). If it was `abandoned` while waiting, no worker was running.

Fix: usually nothing (the next run reads them); otherwise run less often, narrow the scope
(`since_days`, include patterns), or lower `requests_per_minute`.
