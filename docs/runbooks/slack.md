# Slack sources

A scheduled job, or a source added in the web UI (Sources, Slack, Set up), scans Slack channel
messages and the files shared in them with `source: {kind: slack}` (gap T99): only the
channels your own internal Slack app was added to.

Written from the code and its tests against a fake workspace: it has not yet been run against a
real workspace ([real-service-tests.md](real-service-tests.md), `PII_TEST_SLACK_BOT_TOKEN`).

## Before you turn it on

Scanning chat reads what employees wrote. Have your legal team (and works council, where there
is one) review it first. What the scanner does:

- It reads the channels an admin adds the app to, and nothing else. It never joins a channel by
  itself, and never reads direct messages or group DMs.
- It reads message text only: not who wrote it, not when.
- It stores findings by type with a keyed fingerprint, the channel's id and the month: never
  message text, never a channel's name, never a value.
- It changes nothing in Slack: read scopes only.

## What you need

- **Outbound https from the scanner to `slack.com` and `files.slack.com`.**
- **An internal app** in your own workspace (api.slack.com/apps, Create New App, From scratch):
  1. Keep it internal: do not distribute it. Slack limits apps distributed outside its
     Marketplace to one history call a minute and 15 messages a call; internal apps keep the
     normal limits.
  2. Bot token scopes, read only: `channels:read`, `channels:history`, `groups:read`,
     `groups:history`, `files:read`.
  3. Install it to the workspace and copy the **bot token** (`xoxb-...`): into a file only the
     scanner's user can read, or into the panel (kept encrypted under `PII_SOURCE_KEY_FILE`).
  4. Add the app to each channel to scan (in the channel: Integrations, Add apps).

## The job file

```yaml
version: 1
name: chat
source:
  kind: slack
  bot_token_secret: /run/secrets/slack-bot.token
  include: ["*"]            # channel names
  exclude: []
  months: 12                # calendar months back, this one included (1-120)
  files: true               # the files shared in those channels too
```

Then `privacy-scan sources test --job chat.yaml`.

## How it reads

- **Channels**: public and private channels the app is a member of, matched by name. Public
  channels it is not in are counted (`channels_not_member`) so the run shows what it did not
  cover. Archived channels are left out.
- **Messages**: one document per channel per calendar month (UTC), from the channel's first
  month in the window: `channels/<channel id>/<yyyy-mm>.jsonl`. Each message's text is a line,
  oldest first, and a thread's replies follow their parent: a thread belongs to the month its
  first message was posted in. Findings point at the line.
- **Closed months are read once.** A month that has ended is skipped on later runs until the
  job's full rescan (`full_rescan_every`): an edit, a deletion or a late thread reply in an old
  month is seen at the next full rescan. The current month is read on every run.
- **Files**: each file shared in those channels since the window began, read as any file of its
  type, and skipped when unchanged. A file shared in several channels is read once. Types the
  extractors cannot read (video, audio) are counted and not listed. The download goes only to
  `files.slack.com`, with the token; a file over the extraction limit is not downloaded.
- API use: a channel list, then per channel and month a history call per 200 messages and one
  call per thread, plus the file list. Slack's answers of 429 are waited out and retried.

## Errors

| Code | Cause | Fix |
|---|---|---|
| `slack_auth_failed` | The token is wrong, revoked, or the app was uninstalled | Reinstall the app; enter its current bot token |
| `slack_missing_scope` | The token lacks a scope it needs (listing channels or files) | Add the scopes above; reinstall the app |
| `slack_secret_unreadable` | The token file is missing or unreadable | Mount the secret; check its owner |
| `slack_unreachable` | No route to Slack | Allow outbound https to slack.com and files.slack.com |
| `slack_endpoint_not_https` | `api_url` or `files_url` is not https | Leave them unset |
| `slack_list_failed` | Channels or files could not be listed | Run `sources test`; check Slack's status |
| `permission_denied` | The app was removed from a channel, or lacks a scope for it | Add the app to the channel again, or exclude it |
| `asset_vanished` | A channel or file was deleted | Nothing, if on purpose |
| `file_size_limit` | A file, or a month's messages, is over the extraction limit | Nothing; it is reported, not read |
| `throttled` | Slack stayed busy after the retries | Run again later |

Errors never carry the token, channel names, message text or values.

## Limits

- No direct messages or group DMs (they need Slack's Discovery API, Enterprise Grid only).
- Message text only: attachments' preview text, canvases, lists and huddle notes are not read.
- No change watch: `watch: true` does not apply.
