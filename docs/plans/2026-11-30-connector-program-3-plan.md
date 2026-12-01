# Connector program 3: HubSpot, Outreach, Slack, Highspot

Status: proposed 2026-11-30 (user request: "add HubSpot, Highspot, Outreach, Slack";
product discovery, then a spec). The four are numbered SaaS-1..SaaS-4 here; each gets a gap ID
in the requirements-gap plan when the user approves it. 2026-12-01, the user: "start with
HubSpot connector": SaaS-1 is gap T97, built (docs/runbooks/hubspot.md). Then "complete all
connector then push": SaaS-2 Outreach is T98 and SaaS-3 Slack is T99, built (decisions 2 and 4 taken as
recommended: Slack in scope, channels the app is added to, no DMs). SaaS-4 Highspot was then held back: no
API reference was found. 2026-12-01, "start with Highspot connector": built as gap T100 to
the request shapes of a working open-source client (Onyx's); E0 (a real instance) is still the
check of those shapes.

Slack is out of scope in docs/specs/pii-engine-spec.md §1.2 ("SaaS connectors (Slack, ...)").
Building it needs that line changed by a user decision first, as Salesforce and Google Drive
were (T54, T55).

## Part 1: discovery

### Outcome

The share of the places a customer keeps personal data that the scanner can read. Today:
files (local, SMB/NFS, S3, SFTP, SharePoint, OneDrive, Drive), databases (SQL, MongoDB, DB2 for
i), mail (Microsoft 365) and one CRM (Salesforce). A sales team's other systems, a second CRM
(HubSpot), sales engagement (Outreach), sales content (Highspot) and chat (Slack), are not covered.

Baseline: not measured. No customer or prospect is on record as asking for any of the four;
the request is the user's. Measuring it is experiment E5.

### Opportunity tree

```
Outcome: more of a customer's personal-data systems are scanned
|
+-- O1  CRM records outside Salesforce hold contact data, notes and email text
|       -> HubSpot connector (records as tables)               E1, E5
+-- O2  Sales engagement tools copy prospect data and send emails at scale
|       -> Outreach connector (prospects, mailings, calls)      E3, E5
+-- O3  People paste personal data into chat (IDs, phone numbers, files)
|       -> Slack connector (channels the app is added to)       E2, E4, E5
+-- O4  Sales content (decks, case studies, PDFs) carries customer names and data
        -> Highspot connector (items as documents)              E0, E5
```

### What the APIs allow (researched 2026-11-30)

| | HubSpot | Outreach | Slack | Highspot |
|---|---|---|---|---|
| Sign-in | Private (service) app token, Bearer; or OAuth | OAuth 2.0 per user (refresh token); a server-to-server flow exists | A customer-built internal app's bot token | Client key + secret (HTTP Basic); API access enabled by Highspot first |
| Data | CRM objects (contacts, companies, deals, tickets, custom; notes and emails are objects too), files | JSON:API v2: prospects, accounts, mailings, calls, opportunities, users | Messages, threads, files of channels the app is in | Spots, items, item content (files) |
| Limits | 190 requests / 10 s per app (Pro, Ent); 625k–1M a day per account; search has its own limit | 10,000 requests / hour per user | Internal apps keep Tier 3 on conversations.history; apps distributed outside the Marketplace are cut to 1 a minute, 15 messages | Not published |
| Reads like | Salesforce (rows as tables) | Salesforce (rows as tables) | Microsoft 365 Mail (messages as documents) + Drive (files) | Google Drive (files as documents) |
| Documentation | Public | Public | Public | No public reference found; third-party docs only |

Consequences:
- **Slack must be the customer's own internal app.** A shared app of ours, distributed outside
  the Marketplace, would be limited to one history call a minute. With the customer's own
  app (as with Salesforce's Connected App), Tier 3 applies.
- **Slack reads only channels the app is added to.** Direct messages and every private channel
  need Slack's Discovery API: Enterprise Grid only, enabled by Slack on the org owner's request,
  for approved eDiscovery/DLP partners. Not in this program.
- **Highspot is unknown.** API access must be enabled by Highspot support, possibly a paid
  add-on, and its reference is not public. It cannot be specified past its shape until E0.

### Assumptions, ranked (risk × uncertainty; skill's assumption_mapper)

| # | Assumption | Kind | Test |
|---|---|---|---|
| 1 | Highspot API access can be had for a customer and a test instance | feasibility | E0 |
| 2 | Customers need Highspot scanned | desirability | E5 |
| 3 | Customers need Slack scanned, and their legal/works council allows scanning employee messages | desirability | E4, E5 |
| 4 | Coverage limited to channels the app is added to (no DMs) is acceptable | usability | E4 |
| 5 | These four win deals | viability | E5 |
| 6 | Customers need Outreach scanned | desirability | E5 |
| 7 | One org can register an Outreach OAuth app for its own data without a marketplace review | feasibility | E3 |
| 8 | Customers need HubSpot scanned | desirability | E5 |
| 9 | Slack as one document per channel per month gives useful findings and safe locators | feasibility | E2 |
| 10 | An internal Slack app keeps Tier 3 (and how many messages a page) | feasibility | E2 |

Lower risk, already likely from the code: HubSpot and Outreach records fit `sql.rows_result`
as Salesforce does; Highspot items and Slack files fit the file-as-document path as Drive does.

### Experiments (a discovery sprint of about one week)

- **E0 Highspot access (go/no-go).** Ask Highspot support, or a customer's Highspot admin,
  for the API reference and a sandbox with API access. No access: Highspot stops here.
- **E1 HubSpot spike (half a day).** A free developer test account, a private app with
  `crm.objects.contacts.read` and friends; list properties, read pages, search by last
  modified, note the rate-limit headers.
- **E2 Slack spike (one day).** A free test workspace, an internal app with
  `channels:history`, `groups:history`, `channels:read`, `groups:read`, `files:read`; measure
  conversations.history's page size and rate for an internal app; check `not_in_channel` for
  channels the bot is not in.
- **E3 Outreach spike (one day).** A trial org; register an app; sign in for that org;
  confirm no review is needed, whether a `http://localhost` redirect is allowed, and how
  refresh tokens rotate.
- **E4 Slack legal check.** One page for a customer's counsel: what is read (channels the
  admin adds the app to), what is stored (findings by type and masked locator, never text),
  that no message is changed. Ask a pilot customer whether they would turn it on.
- **E5 Demand.** Ask five customers or prospects which of the four they use and whether
  personal data lives there; count the yeses per tool. Proceed with a tool at two or more.

Decision at the end: build, wait, or drop each of the four.

### Recommendation

Build in order of risk: **HubSpot** (lowest risk, the Salesforce shape), **Outreach** (the
Salesforce shape with the browser sign-in), **Slack** (after the §1.2 change, E2 and E4),
**Highspot** (only after E0 says yes).

## Part 2: spec

### Shared by all four

As the existing SaaS connectors (Salesforce T54, Drive T55, Microsoft 365 Mail T63):
- A module in `src/pii_app/connectors/`, standard library only (no extra), through
  `connectors/http.py`: https only, redirects never followed, 429/503 retried (Retry-After),
  the token sent only to the service's own hosts.
- A job kind (`jobs/jobs.py`), a form and sign-in methods in `jobs/saved.py` (FORMS, METHODS),
  so Sources → Add Source shows it with no new UI page; credentials write-only, AES-GCM under
  PII_SOURCE_KEY_FILE, or a secret named on the server (web W43b).
- Locators masked (`connectors/base.mask_locator`); errors are fixed codes `<kind>_*`, never
  tokens, ids, names or values.
- Needs outbound https: an air-gapped site cannot use them.
- Tests against a local fake of the API (as `tests/integration/test_salesforce_connector.py`);
  a real-account test in `tests/integration/test_real_services.py` when `PII_TEST_<KIND>_*` is
  set (T58 pattern). A runbook in `docs/runbooks/<kind>.md`; CLAUDE.md's connector list.

### SaaS-1 HubSpot (`kind: hubspot`), gap T97, built 2026-12-01

- **Sign-in:** a private (service) app's access token, from a secret. Scopes: `crm.objects.
  {contacts,companies,deals}.read`, `tickets`, `crm.objects.custom.read`, and the matching
  `crm.schemas.*.read`. Optional later: OAuth sign-in (a provider in `jobs/oauth.py`).
- **Assets:** one per object type (contacts, companies, deals, tickets, notes, emails, calls,
  custom objects), read as a table: the properties API gives the columns, records the rows,
  through `sql.rows_result` (column classifier, schema drift, retention by column).
  `include`/`exclude` by object name; default: contacts, companies, deals, tickets, notes,
  emails, custom objects.
- **Modes:** `sampled` (search API: newest by `hs_lastmodifieddate`, oldest by `createdate`,
  as Salesforce), `full` (list API, cursor paging, refused over the cell limit:
  `sql_table_too_large`), `metadata_only` (property names only).
- **Limits:** spread requests under 190 per 10 s; the search API's own limit honoured.
- **Errors:** `hubspot_auth_failed` (401), `hubspot_forbidden` (missing scope; names the
  object, not values), `hubspot_unreachable`, `throttled`.
- **Verify:** fake API: listing, three modes, paging, a missing scope skips one object as
  `permission_denied`, 429 retried, a paging link to another host refused.
- **Later:** HubSpot files (File Manager) as documents.

### SaaS-2 Outreach (`kind: outreach`), gap T98, built 2026-12-01

- **Sign-in:** OAuth 2.0 authorization code with PKCE, a person signs in (as Salesforce's
  web W43c): a provider `outreach` in `jobs/oauth.py`; the refresh token kept with the source
  and replaced when rotated (web W43d). Scopes read-only: `prospects.read`, `accounts.read`,
  `mailings.read`, `calls.read`, `opportunities.read`, `users.read`. A job file cannot sign in;
  if E3 shows the server-to-server flow is open to one org, it becomes the job-file method.
- **Assets:** one per resource type, as a table (attributes are columns). Mailings carry the
  email subject and body text: scanned as cell text, never stored.
- **Modes:** `sampled` (`sort=-updatedAt` and `sort=createdAt`, `page[size]`), `full`
  (JSON:API `links.next`, which must stay on api.outreach.io), `metadata_only`.
- **Limits:** under 10,000 requests an hour for the signed-in user.
- **Errors:** `outreach_auth_failed` (sign in again), `outreach_forbidden`,
  `outreach_unreachable`, `throttled`.
- **Verify:** fake API and fake authorize/token endpoints: sign-in, refresh rotation kept,
  three modes, paging stays on the host, 429 retried.

### SaaS-3 Slack (`kind: slack`), gap T99, built 2026-12-01

- **Sign-in:** the customer's own internal app (not distributed), its bot token from a
  secret. Scopes read-only: `channels:read`, `channels:history`, `groups:read`,
  `groups:history`, `files:read`. No `chat:write`, no `channels:join`: the scanner never
  joins a channel by itself; an admin adds the app to each channel to scan.
- **Coverage:** public and private channels the app is a member of. Direct messages and
  group DMs are not read (they need the Discovery API). The report lists public channels the
  app is not in, by masked name, as not covered, so coverage is never overstated.
- **Assets:** one document per channel per calendar month: each message (and its thread
  replies) a segment `message/<ts>`, its text only; author ids are not scanned. The change
  token is the latest message or edit timestamp in that month, so a closed month is read
  once and skipped after; the current month is read every run. A deleted message is gone on
  the next read of its month, and its findings go `not_detected` (jobs/diff.py).
  Files shared in a channel: one document each (`files.list` by channel), read as any file,
  skipped when unchanged; the download goes only to Slack's file host, with the token.
- **Locators:** `channel/<channel id>/<yyyy-mm>`; the channel's name masked, since names can
  hold personal data.
- **Limits:** Tier 3 pacing for history and replies; page size from E2.
- **Errors:** `slack_auth_failed` (invalid or revoked token), `slack_not_internal_app` (Tier 1
  answers seen: the token belongs to a distributed app), `slack_missing_scope`,
  `slack_unreachable`, `throttled`.
- **Privacy:** the runbook states what is read and stored and recommends the customer's
  legal or works-council review before turning it on (E4).
- **Verify:** fake API: channels the bot is not in reported as not covered; a closed month
  skipped; a thread's replies scanned; a deleted message's finding becomes `not_detected`;
  files read as documents; nothing but masked names in locators and the report.

### SaaS-4 Highspot (`kind: highspot`), gap T100, built 2026-12-01 (unverified on a real instance)

- **Sign-in (to confirm in E0):** client key and secret (HTTP Basic) for the instance's API
  host, `https://api-<region>.highspot.com/v1.0`; only that host pattern accepted.
- **Assets:** items in the spots the API user can see (`include`/`exclude` by spot name),
  each item's content read as a document, skipped when unchanged (its modified time or
  version). Links, videos and other items without a file the extractors read are skipped
  and counted. Size checked before download against the extraction limit.
- **Errors:** `highspot_auth_failed`, `highspot_api_not_enabled`, `highspot_unreachable`,
  `throttled`.
- **Verify:** fake API built from E0's reference: listing by spot, download, unchanged
  items skipped, unsupported items counted.

### Order, size and steps

| Step | PR | Size |
|---|---|---|
| 0 | E0–E5 discovery sprint; user decisions recorded | ~1 week, mostly waiting on others |
| 1 | HubSpot connector, fake, runbook | ~2 days |
| 2 | Outreach connector, OAuth provider, fake, runbook | ~3 days |
| 3 | Engine spec §1.2 change for Slack (decision) | — |
| 4 | Slack connector, fake, runbook | ~4 days |
| 5 | Highspot connector (if E0) | ~2 days |
| 6 | Real-account runs for each (T58), recorded | when accounts exist |

Each PR: tests with the gap ID, `pytest`, `ruff check .`, `mypy`, the web tests when the
form changes; the PRD/gap status updated.

## Decisions for the user

1. Is a customer or prospect asking for any of the four? If not, run E5 before building.
2. Slack: change engine spec §1.2, and accept "channels the app is added to, no DMs" for v1?
3. Highspot: who can get API access and a sandbox (E0)?
4. Order: HubSpot, Outreach, Slack, Highspot, as recommended?

## Sources

- HubSpot: [private apps](https://developers.hubspot.com/docs/apps/legacy-apps/private-apps/overview),
  [usage guidelines](https://developers.hubspot.com/docs/developer-tooling/platform/usage-guidelines),
  [usage details](https://developers.hubspot.com/docs/api/usage-details)
- Outreach: [getting started](https://developers.outreach.io/api/getting-started),
  [making requests](https://developers.outreach.io/api/making-requests)
- Slack: [rate limit changes for non-Marketplace apps](https://docs.slack.dev/changelog/2025/05/29/rate-limit-changes-for-non-marketplace-apps/),
  [rate limits](https://docs.slack.dev/apis/web-api/rate-limits),
  [conversations.history](https://docs.slack.dev/reference/methods/conversations.history.md),
  [Discovery APIs guide](https://slack.com/intl/en-fi/help/articles/360002079527-A-guide-to-Slacks-Discovery-APIs)
- Highspot (third party only): [Glean connector](https://docs.glean.com/connectors/native/highspot/home),
  [Workato connector](https://docs.workato.com/en/connectors/highspot.html),
  [Simpplr permissions](https://help.simpplr.com/en-US/simpplr/article/E7CIMbA3-permissions-security-highspot)
