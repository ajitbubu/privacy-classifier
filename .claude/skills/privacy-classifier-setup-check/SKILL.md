---
name: privacy-classifier-setup-check
description: "Check whether this machine has the tools the privacy-classifier harness needs (the plugins, skills, MCP servers, CLIs, and API-key variables in its tools registry) and explain how to add what is missing. Use on 'check my setup', 'is my environment ready', 'onboard this machine', 'why is tool X unavailable', after cloning the project, or when a harness skill reports a missing tool. Read-only: it installs nothing without approval."
model: inherit
effort: low
---

# privacy-classifier setup check

The harness names its tools by role in
`.claude/skills/privacy-classifier-orchestrator/references/tools.md`. This skill checks each one
on the current machine. It changes nothing.

## Step 1: prefer the full check

If the `agentic-harness:harness-doctor` skill is available in this session **and** the installed
agentic-harness plugin is version 0.10.0 or later, invoke it with the registry path above and
stop here. It reports every status, including stale and disabled installs, and proposes pinned
install rows. If it is not available, or older, continue with the inline check.

## Step 2: inline check

Read `tools.md`. For each row, check the **preferred** tool and then its **alternative**, using
the `Kind` column (infer it from the tool name when the column is missing):

| Kind | How to check (read-only) |
|---|---|
| `cli` | `command -v <cmd>` succeeds |
| `skill` | a `<name>/SKILL.md` exists under `.claude/skills/`, `~/.claude/skills/`, or `~/.agents/skills/` (a symlink must resolve) |
| `plugin` | the plugin appears as installed and enabled in `claude plugin list` |
| `mcp` | the server name appears in `claude mcp list`, `.mcp.json`, or `/mcp`; `claude mcp list` starts every server and can be slow, so warn first |
| `env` | the variable is set; test for presence only, **never print its value** |
| `remote` | a claude.ai connector; ask the user to confirm it in `/mcp` |

A `+`-joined kind needs every part.

## Step 3: report

| Role | Tool | Status | Next step |
|---|---|---|---|

Status is **ok**, **missing**, **disabled**, **broken** (a symlink or install path that points
nowhere), or **unconfirmed** (remote, or a check that could not run). When the full check ran,
its statuses map onto these: stale and broken-link → broken; disabled-here → disabled;
unknown-remote and cannot-check → unconfirmed. When the preferred tool is missing but the
alternative is ok, say the harness still works on the alternative.

## Step 4: help with what is missing

For each gap, show the row's `Source` (the install command) and what it will change. Do not run
it: installing is a harness change. Offer to apply the missing installs through harness setup,
which asks for approval one command at a time and shows each tool's provenance first.
Credentials stay with the user: name the variable or login step, never ask for the secret.

For the most thorough check, the agentic-harness plugin provides `harness-doctor`:
`claude plugin marketplace add MrBogomips/agentic-harness` then
`claude plugin install agentic-harness@mrbogomips-harness`. This is optional; the check above is
complete on its own.
