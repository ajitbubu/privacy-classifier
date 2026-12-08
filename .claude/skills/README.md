# Project skills

One skill per job, each in one of the nine categories below. A skill that starts to cover two
categories should be split.

Each skill is a hub and spokes (progressive disclosure): `SKILL.md` is about 20-30 lines with
the rules that always hold and a table matching the situation to one file; the spoke files beside
it hold the steps. Read only the spoke the situation needs. When adding a spoke, link it from the
hub's table; keep hubs short.

| Category | Skill | Use it to |
|---|---|---|
| Library & API Reference | `detection-core` | change detectors, labels, merge, resolution, normalization or writers safely |
| Product Verification | `drive-local-app` | check a change in the running app with synthetic files |
| Data & Analysis | `store-queries` | answer questions from the store and eval results, counts and codes only |
| Business Automation | `ship-slice` | take one slice from spec entry to a pushed commit |
| Scaffolding & Templates | `new-connector`, `new-migration` | add a source kind, or a store schema change |
| Code Quality & Review | `privacy-review` | check a diff against the non-negotiable rules |
| CI/CD & Deployment | `docker-rebuild` | rebuild the local Docker app from a commit (on the user's word only) |
| Incident Runbooks | `source-run-triage` | go from a failed or stuck run's code to a cause and fix |
| Infrastructure Ops | `test-containers` | start and stop the disposable test databases safely |
| Orchestration | `privacy-classifier-orchestrator` | the repo's entry point: triage every request, then run the agents in `.claude/agents/` (implement, review, verify, investigate) |
| Infrastructure Ops | `privacy-classifier-setup-check` | check this machine has the tools in the orchestrator's `references/tools.md` |

The rules in `CLAUDE.md` override any skill.
