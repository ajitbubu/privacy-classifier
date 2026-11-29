# Plan: build the design system, the detection and redaction dashboards, and persona homes

Date: 2026-11-29. Branch: feat/design-system (PR #84 holds DESIGN.md). Source of truth for the
look: DESIGN.md (approved by /design-consultation, 2026-11-29). Spec items: web plan Phase 7,
W64-W67 (added to docs/plans/2026-11-21-web-design-completion-plan.md before code).

## Problem

The user asked for a more professional UI, separate detection and redaction dashboards, and a
persona-based flow. DESIGN.md now defines the look (slate and ink, one accent for actions, focus
and verified copies; coverage as texture; Archivo, Atkinson Hyperlegible Next, JetBrains Mono;
detection as a map, redaction as a proof sheet; persona homes that never change access). The app
still uses the 2026-11-28 Control Room tokens with Inter, has one Overview mixing uploads and
sources, a Redaction page (web W28) that is a list of jobs, and no persona setting.

## What exists (reuse)

- web/src/styles/tokens.css: every app colour as a token, light and dark, mapped onto the
  vendored DS variables; tokens.test.ts checks AA contrast and that no raw colour is in app.css.
- web/src/status/badges.tsx: the one state-to-badge map (TIER and INVENTORY added in W63).
- web/src/shell/sections.ts: the one section list (sidebar and command palette).
- api/overview.py (web W26): uploads and sources apart (web K15), hotspots, weekly trend.
- api/redaction_overview.py (web W28): redaction totals (redacted, awaiting, files written,
  files not redacted), jobs, what waits for approval; upload items only (sources are never
  changed in place).
- api/inventory.py (web W62): systems, coverage classes per source, data types, risk.
- Findings (web W25): Needs Action for sources; the review queue for analysts.

## Proposed work

### W64 Restyle to DESIGN.md (no behaviour change)
- tokens.css values to DESIGN.md (risk High #B42318, Medium #B54708, done #7A8594, uncharted
  #AEB7C2, coverage ink); dark values from DESIGN.md.
- Fonts: add @fontsource-variable/archivo and @fontsource-variable/atkinson-hyperlegible-next;
  remove Inter and Source Sans 3; headings, figures and page titles in Archivo; body and tables
  in Atkinson; JetBrains Mono stays.
- A CoverageTexture component and CSS pattern tiles (solid, stipple, hatch, cross-hatch,
  outline), used by CoverageCell (Inventory) and every coverage badge; each with its label.
- Breakpoints by the table's own width (CSS container queries): fixes the 800 px Inventory
  Owner column found in the 2026-11-29 layout check.
- Sidebar grouped: Overview; Detection (Dashboard, Inventory, Findings, Sources, Scans);
  Redaction (the Redaction page); Policies; Reports; Lookup (admins). Only pages that exist (D2).
- Regression: every page's tests and e2e flows unchanged in behaviour; before/after e2e
  screenshots at 1440, 1024 and 800 px reviewed in PR #84 (D10).

### W65 Detection dashboard (/detection)
- Figures: systems scanned, objects, not fully read (with texture), high risk.
- Estate coverage bar (read in full, sampled, partly read, failed, column names only) with
  counts: totals of store.inventory_coverage.
- Where personal data lives: worst-risk-first systems (the inventory's systems, top N, link to
  the Inventory), coverage strip per row.
- Data types found: the number of systems holding each type (D9).
- Sources only; a link to Scans for uploads (D4).
- API: GET /v1/inventory gains `estate` (coverage class totals, types with system counts), from
  the same rows and caches as `counts` (D2); counts only, never a value.

### W66 Redaction dashboard (/redaction)
- The proof-sheet look: ink and grey; blue only on verified copies.
- Figures: awaiting approval, verified copies, not redacted (with reasons) (D8).
- The job steps strip (Detection done, Style chosen, Preview and approve, Write copies, Verify
  by re-scan) for the job needing attention; the existing jobs list below; receipts linked.
- API: api/redaction_overview.py as is, plus anything the figures need.

### W67 Persona homes
- Personas: privacy officer, security, legal, analyst. "Viewing as" in the top bar.
- "/" opens the persona's home: Inventory, Detection dashboard, Redaction dashboard, Findings
  (Needs action). A persona never changes what a person may do (roles stay viewer, reviewer,
  admin) and grants nothing.
- Storage of the choice: per browser, like the theme (D3). No persona chosen: "/" opens the
  Overview, now at /overview (D5).

## Open questions (for the eng review; all settled, see below)

1. Persona homes were deferred until after the 2026-12-13 DPO demos (eng D9, TODOS.md). The user
   now asks for them. Reverse D9 now, or keep them after the demos?
2. Where the persona choice is stored: per person on the server (migration) or per browser.
3. Does the Detection dashboard include upload scans (counted apart, web K15) or only scheduled
   sources?
4. What happens to the Overview: kept as a combined summary, or replaced by persona homes?
5. Order and PR shape: four PRs (W64-W67) or fewer.

## Eng review decisions (2026-11-29)

- D1 (user): persona homes are built now, before the 2026-12-13 demos; reverses Data Inventory
  eng D9 (decision log 29584ad7). A persona never changes access.
- D2 (user): smaller arrangement. No /v1/detection module: GET /v1/inventory gains an `estate`
  block (coverage class totals, data types with counts) from its existing per-source caches, so
  the dashboard and the Inventory count the same way. The redaction dashboard is the existing
  Redaction page (web W28) rebuilt; the sidebar lists only pages that exist (no Jobs or Receipts
  pages: jobs stay on the Redaction page, receipts per file in Scan Results, linked).
- Scope record: feature answers: D1 include W67; structure: B (D2); accepted scope: W64 restyle,
  W65 Detection page on /v1/inventory `estate`, W66 Redaction page rebuilt, W67 persona homes;
  pending remedies: persona storage, uploads on the detection dashboard, the Overview's fate, PR
  shape (all settled below).
- D3 (user): the persona is kept per browser (localStorage, try/catch, like shell/theme.ts). No
  migration, no route; nothing about it reaches the server.
- D4 (user): the Detection page shows scheduled sources only (it reads /v1/inventory alone) and
  links to Scans for uploads (web K15: the two kinds of count never share a page figure).
- D5 (user): the Overview stays, moved from "/" to /overview, first in the sidebar; with no
  persona chosen, "/" opens it.
- D6 (user): two PRs. PR #84 = DESIGN.md + W64 restyle; a second PR = W65-W67.
- D7 (user): the done badge's text is text-muted (#4F5B6D, about 6.1:1 on done-tint); #7A8594
  only for fills, strips and icons. DESIGN.md amended (Decisions Log).
- D8 (user): the Redaction page has three figures: Awaiting approval, Verified copies (accent;
  totals.files_written: a kept copy has passed its re-scan, redaction_overview.py:4-6), Not
  redacted (totals.files_not_redacted, with reasons). No "Copies written" figure.
- D9 (user): "Data types found" counts the systems holding each type (current findings not
  marked not sensitive, from the cached Standing), never a sum of values across sampled and full
  reads.
- D10 (user): restyle regression = the e2e flows' screenshots taken on main and on the branch,
  reviewed side by side at 1440, 1024 and 800 px, attached to PR #84. No pixel-diff harness.

### Build notes from the review (no decision needed)
- Coverage textures are CSS gradients (repeating-linear-gradient, radial-gradient), never data:
  or SVG URLs: the CSP allows images from self and blob only (src/pii_app/server.py:51). Each
  texture always has its text label (forced-colors mode drops backgrounds).
- Fonts: @fontsource-variable/archivo (OFL, 5.3.0; import its wdth.css for the width axis) and
  @fontsource-variable/atkinson-hyperlegible-next (OFL, 5.3.0). The vendored DS sets --font-sans
  to Inter (web/src/ds/tokens.css:374): override in web/src/styles/tokens.css, never edit the
  vendored file. Remove @fontsource-variable/inter and @fontsource/source-sans-3 only once no
  import is left.
- Routing: ROUTES.overview becomes /overview; "/" renders a PersonaHome redirect (Navigate
  replace) to the persona's home, or /overview with none; isCurrent's "/" special case moves to
  /overview; e2e/flows.spec.ts:506 goes to /overview. Every GET the homes read is a viewer read
  (routes.py:220), so any persona home opens for any role.
- The persona never changes the sidebar's items or order; Lookup stays admins only under every
  persona (test).
- `estate` is computed over the same `matching` rows as `counts` (inventory.py:357), so a
  filter narrows both alike; never-scanned and deleted sources add nothing to coverage totals.

## Not in scope

## Not in scope
- New detection, connectors or scoring; no change to what any API returns beyond new read
  fields; the P1 DPDP legal review (the user said to set it aside).

## Test plan (from the eng review)

PR #84 (W64 restyle):
- web/src/styles/tokens.test.ts: AA for every text pair in both themes with the new values,
  including badge-done (text-muted on done-tint) and the risk badges; no raw colour in app.css.
- CoverageTexture: one test per class (solid, stipple, hatch, cross-hatch, outline) that the
  label text is rendered and no `url(` appears in its style (CSP).
- Every existing vitest and e2e flow passes unchanged; e2e screenshots on main and on the branch
  at 1440, 1024 and 800 px reviewed (D10); the 800 px Inventory Owner column visible.
- npm run build and npm run check:bundle (fonts served from the app's own origin).

Second PR (W65-W67):
- tests/unit/test_inventory.py: `estate` coverage totals equal the sum of each system's
  coverage counts; filters narrow `estate` like `counts`; never-scanned and deleted sources add
  nothing; type system counts leave out suppressed and not-sensitive findings and candidates;
  no value, masked or otherwise, in the response.
- Detection page (vitest): figures, coverage bar legend with text labels, worst-risk-first rows,
  empty estate says nothing was scanned (never "safe" or "none found" in green), API error shown
  with the errors copy, Scans link for uploads.
- Redaction page (vitest): three figures (D8), steps strip for the job needing attention, no
  jobs empty state, not-redacted reasons listed, "Verified copies" the only accent figure.
- Persona (vitest): "/" redirects to each persona's home; no persona or unreadable storage opens
  /overview; storage that throws is ignored; sidebar items identical under every persona;
  Lookup admin-only under every persona; command palette unchanged.
- e2e: flows.spec.ts:506 to /overview; a new flow: choose "Security" and reload, "/" opens the
  Detection page.

## Failure modes

| Codepath | Failure | Test | Handling | User sees |
|---|---|---|---|---|
| /v1/inventory estate | a never-scanned source counted as "none found" | unit | excluded from totals | its own "Not scanned" row |
| Detection page | /v1/inventory fails | vitest | errors copy | message, no zero figures |
| Persona storage | localStorage throws (private mode) | vitest | try/catch, no persona | Overview |
| Font load | woff2 blocked | build check | system fallback stack | readable text, other font |
| Coverage texture | forced-colors drops backgrounds | vitest (label) | text label always shown | the label |

## Outside voice (independent subagent, 2026-11-29): adopted fixes

Checked against the code; all within the approved scope, adopted without a new decision:
1. A scanned source with no listed objects (first run failed before listing, or still running)
   reads as "complete" (`_coverage_view` falls back to "complete", inventory.py:161): it is shown
   as uncharted and counted as not fully read; unit test. (Pre-existing since W62; fixed in the
   second PR because the estate totals depend on it. Zero objects never reads as read in full.)
2. `estate` is built from `matching` rows with state "scanned" only, with its own
   `systems_scanned` and `high_risk`; `counts` stays as it is for the Inventory. The test sums
   scanned rows only.
3. Command palette: JUMPS `o` becomes "/overview" (CommandPalette.tsx:22, otherwise `g o` and
   the shortcut list throw); a test that every jump resolves to a section.
4. Type counts use the Inventory's own rules so a click-through shows the same systems: systems
   where the type is found (Standing.found) and, apart, systems where only a column name
   suggests it (candidates), shown as "+N by column name". Still systems, never values (D9).
5. Redaction: figures carry units (Awaiting approval: items; Verified copies and Not redacted:
   files). The steps strip shows one scan chosen by a fixed rule from data the page already has:
   the oldest scan waiting for approval ("Preview and approve"), else the newest running job
   ("Write copies"), else the newest finished job ("Verify by re-scan"); vitest per case.
6. Font families are registered as "Archivo Variable" and "Atkinson Hyperlegible Next Variable"
   (Fontsource naming, as "Inter Variable" today): tokens list the variable name first, then the
   static name, then the fallback stack.
7. SECTIONS gains a `group` field (detection, redaction); every label stays unique on its own
   ("Detection", not "Dashboard") for the palette and the top bar.
8. A persona sets the home page only, no default filter (DESIGN.md amended); dark tints defined
   as the dark hue mixed 16% into surface-dark, held to AA by tokens.test.ts.

## GSTACK REVIEW REPORT

| Review | Trigger | Runs | Status | Findings |
|---|---|---|---|---|
| Eng Review | /plan-eng-review | 1 | CLEAR | 10 decisions (D1-D10, all the recommended option), 8 outside-voice fixes adopted |
| Design Review | /plan-design-review | 0 | n/a | DESIGN.md approved by /design-consultation the same day |
| Outside Voice | native subagent | 1 | done | 8 findings, 6 confirmed in code, 2 plausible; all adopted |

- Scope: W64 restyle (PR #84 with DESIGN.md); W65 Detection page on /v1/inventory `estate`, W66
  Redaction page rebuilt, W67 persona homes (second PR). Persona homes reverse Data Inventory D9.
- Not in scope: new detection, connectors or scoring; server-side persona storage; pixel-diff
  baselines; the P1 DPDP legal review.
- Unresolved: none.
- VERDICT: ENG CLEARED, ready to build.
