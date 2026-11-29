# Web UI redesign plan (CEO review working plan)

Status: in review (/plan-ceo-review, 2026-11-27). Nothing here is approved until its ledger row says so.

User's ask (2026-11-27): change the entire UI, which "doesn't look like a corporate enterprise
website"; come up with a new design; keep detection and redaction separate (web K19); leave out
what regulation does not require; study competitor products; something out of the box.

## Step 0A: Premise

**The real problem.** Every screen is the same stack of same-weight white cards, each with a
title and an explanatory sentence, under a dark seven-item rail, in the system font. Configure
Detection opens on ten regulation packs and 79 switches. An empty Overview is a page of dashes.
It reads as a generic admin template, and the product's real strengths (values never shown,
the original only on request and recorded, every redacted copy re-scanned) are grey sentences.

**Target outcome (for the approved restyle, R4).** The same screens and flow, made calm, dense
and precise; the main path shows only what a regulation requires (R3); the strengths become
things a person sees (E1, E2); a regulation-required task gets its screen (E3).

**Cost of doing nothing.** The product looks like every internal admin tool, and demos compete
on looks with funded DSPM vendors.

### Premise table

| Premise | Claim | Receipt | Verdict |
|---|---|---|---|
| P1 | 14 page routes plus /oauth/callback and /dev/components | web/src/App.tsx:59-79 | measured |
| P2 | 21 page files, ~13.1k lines in pages, shell, components | `wc -l` over web/src/{pages,shell,components} | measured |
| P3 | 10 regulation packs; GDPR (63 of 79 types) preselected | src/pii_app/policy/catalog.py PACK_LABELS; web/src/setup.ts:27 | measured |
| P4 | 8 redaction styles | src/pii_app/transform/redact.py STYLES | measured |
| P5 | The UI is built on a vendored copy of the company design system (224 KB bundle). Inter is already self-hosted (@fontsource-variable/inter, imported at web/src/styles/app.css:4); mono falls back to Consolas. (Corrected in Section 1: an earlier draft said the system font shows.) | web/src/ds/README.md:6; web/package.json:15; web/src/ds/tokens.css:374-377 | measured |
| P6 | Detection and redaction are separate flows | web plan K19 (docs/plans/2026-11-21-web-design-completion-plan.md) | binding |
| P7 | Values are shown only as shapes; the original only on request, recorded | web plan K1, K6, K20 | binding |
| P8 | Zero findings never look safe; completed is grey, not green | CLAUDE.md non-negotiable rules; web plan K10 | binding |
| P9 | A pack does not establish that a regulation applies | CLAUDE.md; Configure copy | binding |
| P10 | Model scores are uncalibrated unless measured | CLAUDE.md non-negotiable rules | binding |
| P11 | POST /v1/lookup searches scheduled sources only, admin, recorded | src/pii_app/api/routes.py:2049-2071, 179 | measured |
| P12 | redaction_files stores status, reason_code, output_key, finished_ms, residuals only | migrations 0002, 0028 | measured |

unverified=0

## Landscape (search 2026-11-27)

- Layer 1 (tried and true): data security posture tools (Cyera, BigID, Varonis, Securiti) lead
  with an inventory and a risk dashboard; redaction tools (Pdftools AI Smart Redact, Nitro Smart
  Redact, eDiscovery tools) show a document with suggested redactions, a person approves each,
  and an audit trail records who did what.
- Layer 2 (what people say): dashboards fail when findings have no next step; counts keep
  growing until people stop trusting them; measure time to close.
- Layer 3 (first principles, logged as a eureka): detection needs no regulation, so asking for
  one before a scan is backwards; and a queue of decisions beats a wall of counts. The second
  half was offered as approach B and not taken (D4); the first half returns as R5 below.

## Step 0C: Dream state

```
  CURRENT STATE                    THIS PLAN (R4 restyle)           12-MONTH IDEAL
  15 screens of stacked cards,     same screens and flow, calm      a privacy workbench: the
  system font; packs + 79          and dense; Advanced holds what   document as the interface,
  switches up front; dashes on     regulation does not require;     receipts auditors keep,
  Overview; strengths hidden in    document viewer, receipts,       person requests answered in
  grey text                        lookup, palette, dark theme      one place
```

## Decision ledger

| ID and owner | Contract and evidence | Current | Proposed | Status | Exact approval and scope |
|---|---|---|---|---|---|
| R1 (user) | What "enterprise" means for the look | Premium and precise: calm, dense, confident screens (Linear, Vanta, Stripe Dashboard); data and decisions are the visual interest | | approved | D1 answer 2026-11-27: "Premium and precise". Scope: the visual direction of every redesigned screen |
| R2 (user) | The company design system | Own visual language for this app (tokens, type, signature screens); reuse the DS's dialogs, tables, inputs where they fit; tell its maintainers (TODOS.md DT10: the hand-off of this app's additions to the design system's maintainers) | | approved | D2 answer 2026-11-27: "Own language, reuse parts". Scope: web/src/ds stays vendored; new tokens and components live in the app |
| R3 (user) | What "not required by regulation" removes | Hide from the main path, keep in the product: packs, extra styles, label options and charts move under Advanced or stay API-only; nothing deleted | | approved | D3 answer 2026-11-27: "Hide, keep in product". Scope: UI only; no backend capability removed |
| R4 (user) | The redesign approach | A) Restyle today's screens: new tokens, type and layout on the existing screens; flow and steps stay. With R3, Configure keeps its step but its packs and switches fold under Advanced. New screens only where an accepted extra needs one (E3) | | approved | D4 answer 2026-11-27: "Restyle today's screens". Scope: visual language and layout of every screen; no flow changes; B (queue home, regulation lens) and C not taken. The E3 route comes with E3's own approval (D8: "a new screen") |
| E1 (user) | Document-first detection viewer | section 4 | | approved | D6 answer 2026-11-27: "Add to this plan" |
| E2 (user) | Verification receipt per redacted copy | section 4; effort re-estimated S to M after spec review (new API, PDF, data from three tables) | | approved | D7 answer 2026-11-27: "Add to this plan"; the re-estimate is shown at document approval |
| E3 (user) | Person lookup screen on /v1/lookup | section 4 | | approved | D8 answer 2026-11-27: "Add to this plan" |
| E4 (user) | Command palette and shortcuts, navigation only | section 4 | | approved | D9 answer 2026-11-27: "Add to this plan" |
| E5 (user) | Dark theme | section 4 | | approved | D10 answer 2026-11-27: "Add to this plan" |
| R5 (user) | What Configure starts with once packs fold under Advanced (R3) | Every built-in data type (79), Balanced: the start request sends pack "EVERYTHING", which the API already has (src/pii_app/policy/catalog.py:239; ScanConfig.pack is required, routes.py:545), so the scan records "Everything", never GDPR. Custom types stay off until switched on (PRD C2, as today); sensitive types stay review-only. Packs and switches under Advanced. A change in what scans find by default: the Configure line says "Looks for every built-in data type", and the W53 plan entry records the change | | approved | D11 answer 2026-11-27: "Every data type". Scope: web/src/setup.ts default and Configure's main path; no backend change; saved policies still start a scan as before |
| R6 (user) | Whether the lookup (E3) covers uploads | Sources only; the screen says plainly that uploads are not searched; uploads deferred to TODOS.md | | approved | D12 answer 2026-11-27: "Sources now, uploads deferred". Scope: E3 uses /v1/lookup as built |
| S1-A (user, Section 1) | Guard the seam between app tokens and the DS's CSS variables | A unit test lists every DS variable the tokens map to and fails if the vendored bundle no longer has it | | approved | D14 answer 2026-11-27: "Add the test". Scope: one P1 unit test |
| O1 (user, outside voice) | Receipt counts after file deletion (finish_delete removes approval_items and occurrences, store.py:3514) | Freeze per-type counts written on redaction_files when the copy is written (migration 0032, JSON, counts only); copies written before it say "counts not recorded" | | approved | D15 answer 2026-11-27: "Store counts at write time". Scope: E2 data source and one migration in P3 |
| O2 (user, outside voice) | Dark theme over app.css's 49 hard-coded colors | Convert all 49 app.css colors to tokens in P1; E5 effort S to M | | approved | D16 answer 2026-11-27: "Convert all colors in P1" |
| O3 (user, outside voice) | Gate on the visual direction | P0 before P1: mockups of Overview, Configure, Detection Review in light and dark, a few variants; the user picks one; P1 builds it | | approved | D17 answer 2026-11-27: "Mockup gate before P1" |
| P0 (user) | The look P1 builds | C "Control Room" (P0 look gate, 2026-11-28): cool slate surfaces, electric-blue accent, compact density, content in bordered panels, quiet category dots and underlines, grey completed states. Values below | | approved | design-shotgun answer 2026-11-28: "C Control Room", confirmed "Yes, approve C". Scope: P1's tokens.css and layout density |

Dropped after spec review (never approved, were only in the delight list): compact 28 px
density, first-run empty states, animated progress rows, a notices bell. Notices keep their
current behavior, restyled.

## What regulation requires of the UI (the main path)

| Capability | Why (regulation) | In the app today |
|---|---|---|
| Know where personal data is | GDPR Art. 30 records; DPDP s. 8; HIPAA risk analysis | scans, sources, Findings |
| Answer a person about their data | GDPR Art. 15, 17; DPDP s. 11-13; CCPA right to know and delete | /v1/lookup (no screen until E3) |
| Remove or mask it, verified | GDPR Art. 25, 32 (pseudonymisation); HIPAA Safe Harbor; PCI DSS 3.4 | redaction jobs, verification |
| A record of who did what | GDPR Art. 5(2), 30; HIPAA 164.312(b) | scan events, decision history, original_viewed |
| Delete on time | GDPR Art. 5(1)(e); DPDP s. 8(7) | retention sweep, Delete Scan Files Now |

Not required on the main path: choosing a regulation before a scan (a pack never establishes
that a regulation applies, P9), 8 redaction styles, label text and numbering, weekly charts,
style comparison.

## Mode

SCOPE EXPANSION (D5 answer 2026-11-27, "Scope expansion"; recommended was reduction).

## Step 0F/0G: Expansion

**10x check.** Make the strengths visible: values never shown, the original only on request
with an audit line, every redacted copy re-scanned and verified, and fast by keyboard.

**Platonic ideal.** The document is the screen; each redacted copy comes with a receipt; a
person's request is answered on one screen; light and dark; a command palette.

| ID | Proposal | Effort | Risk | Status |
|---|---|---|---|---|
| E1 | Document-first detection viewer | M | medium | accepted (D6) |
| E2 | Verification receipt per redacted copy | M (was S) | low | accepted (D7) |
| E3 | Person lookup screen on /v1/lookup | M | medium | accepted (D8) |
| E4 | Command palette and shortcuts | M | low | accepted (D9) |
| E5 | Dark theme | M (was S; O2) | low | accepted (D10) |

## The plan (accepted scope)

Plan IDs (cited in code and tests, as test_spec_traceability requires): web W52 foundation
(tokens, fonts, shell, R1, R2), W53 most-seen screens with R3, W54 detection and redaction screens
with E1, W55 receipt (E2), W56 person lookup (E3), W57 palette (E4), W58 dark theme (E5), W59
section screens. Each is added to docs/plans/2026-11-21-web-design-completion-plan.md before
its code.

### 1. Visual language (R1, R2)

- **Surfaces, not cards.** A page is one canvas: a header (title, one line of meta, the primary
  action on the right), then sections separated by space and a hairline. Boxes only for things
  acted on as a unit (a dialog, a decision panel).
- **Type.** Inter (already self-hosted through @fontsource-variable/inter) and JetBrains Mono
  (OFL, added the same way through @fontsource, so the CSP's font-src 'self' covers it); 13/14 px body, 20/24 px page titles, tabular figures for
  numbers, mono for shapes, IDs and job files.
- **Color.** A graphite neutral scale, one accent for primary actions and focus, category colors
  kept but quieter (a 2 px underline or a dot). Completed and zero-findings states are grey,
  never green (K10, P8).
- **Density.** Table rows 36 px; numbers right-aligned; long text truncated with the full text on
  focus or hover.
- **Shell.** A 232 px sidebar with icon and label, the same sections plus Lookup for admins
  (E3); a top bar with breadcrumbs, the palette trigger (E4), theme switch (E5), and the
  signed-in person. Below 768 px the sidebar becomes the top bar's menu button, as the rail does
  today; no page scrolls sideways at 375 px. Notices behave as today, restyled.
- **Copy.** The explanatory sentence under every title goes, except sentences a rule requires
  (P9, K6, K10, P10), which move next to the control they qualify.
- **Motion.** 120-180 ms ease-out on panels and state changes; none with prefers-reduced-motion.
- **Tokens.** web/src/styles/tokens.css: color, type, space, radius, shadow, motion, light and
  dark. DS components still used are restyled by mapping the DS's CSS variables to app tokens;
  the vendored bundle stays unchanged. P1 starts with a spike over bundle.js (601 CSS variable
  uses, 13 hard-coded hex colors, inline styles) and bundle.css (26 variable uses), listing any DS
  part whose colors cannot follow the tokens or the dark theme; those are wrapped or replaced by
  app components.

### 2. Main path versus Advanced (R3)

| Screen | Main path | Under Advanced (kept, folded) |
|---|---|---|
| Configure Detection | "Looks for every built-in data type" (R5), Balanced, Start Detection; saved policies as starting points | the 10 packs, the 79 per-type switches, custom types, Strict |
| Redaction style | Label (default) and Black out; Pseudonymize and Tokenize when configured; always the style the scan or its saved policy already carries (K19), with Advanced opened when that style or its per-type styles live there | Asterisks, Partial mask, Generalize, Hash, label text, numbered labels, per-type styles |
| Redaction Preview | samples by page or message, Approve | Compare with another style |
| Overview | the four totals, Risk Hotspots, Active Scans | Found and Redacted by week, Redaction by pack (behind "More") |

### 3. Screens, in the order they change

| Phase (ID) | Screens (route or place) |
|---|---|
| P0 Look gate (O3) | done 2026-11-28: three directions (A Graphite Ledger, B Ink & Paper, C Control Room) as HTML mockups of Overview, Configure and Detection Review in light and dark; the user chose C. Reference: docs/designs/ui-redesign-p0/ (approved-C-control-room.png, mock.html). C's values for tokens.css: light bg #f4f6f9, sidebar #e9edf2, panel #ffffff, line #d9dfe7, text #0b1220, muted #4f5b6d, accent #2563eb; dark bg #0a0e14, sidebar #0d121a, panel #0f151f, line #1e2733, text #dfe6f0, muted #8c99ab, accent #3b82f6; 12.5 px body, 18 px page titles, 30 px table rows, 4 px corners, 232 px sidebar; category dots PI #3b82f6, PHI #14b8a6, PFI #f59e0b, Sensitive #8b5cf6, Online IDs #94a3b8, Credentials #ef4444 (all subject to the AA test) |
| P1 Foundation (W52, W57, W58) | tokens and fonts; all 49 hard-coded app.css colors converted to tokens (O2); shell: Sidebar, TopBar, Notices; primitives: PageHeader, Section, table and badge styles, EmptyState; palette (E4); theme switch (E5) |
| P2 Most seen (W53) | Overview (/), Scans (/scans), Upload Files (/scans/new), Configure Detection (/scans/:id/configure), Scan in Progress (/scans/:id), Scan Results (/scans/:id/results) |
| P3 Detection and redaction (W54, W55) | Detection Review (/scans/:id/detections, E1), Redaction Job style (/scans/:id/redaction-job), Redaction Preview (/scans/:id/preview), the side-by-side inside them (E1), receipt (E2), Redaction section (/redaction) |
| P4 Sections (W59, W56) | Sources (/sources), Findings (/findings), Policies (/policies), Reports (/reports), the Redacted Log (inside Scan Results), Person lookup (/lookup, E3), the sign-in form (SessionGate), OAuth callback (/oauth/callback) |

**Rollout.** One PR per phase, in order. P1 applies the tokens and fonts app-wide, so every
screen gets the new type, color and shell at once; P2-P4 then change layouts screen by screen.
Between phases no screen mixes two palettes, only old layouts in the new look. No feature flag:
each phase is reviewed, merged and reversible by revert.

### 4. Extras

**E1 Document viewer (W54).** The file's text, as shapes, fills the main column at a readable
measure; every detection is its shape with a category underline (K1). A PDF's or image's pages
are the original (W45: reviewers and admins only, on request, recorded), so they appear only
after Show Original, never by default (K1, K6); a
position strip at the right edge marks where detections are; j and k step to the next and
previous detection; the inspector on the right shows the selected one: data type, found by, why,
status, and its score labelled uncalibrated (P10). Show Original stays a button for reviewers and
admins, recorded as today (K6), never a single-key shortcut. Detection Review uses it read-only
(K19). In the redaction side-by-side, the right side shows what the copy will write, from
document?style= (W34), as today; the written file itself stays a download. APIs (existing):
GET /v1/upload-scans/{id}/files/{file}/document and .../pages/{page}.

**E2 Verification receipt (W55).** For each redacted copy, values never shown:

| Field | Source |
|---|---|
| file name as shown today (already masked at upload) | scan_files.display_name |
| job, style, approved by and when | the approval (approvals, approval_items) and the redaction run |
| counts written per data type (verified copies) | redaction_files.written_counts, frozen when the copy is written (migration 0032, O1); copies written before 0032: "counts not recorded" |
| counts approved for redaction, per data type (not_redacted, failed) | approval_items decided Redact, joined to occurrences; after file deletion these are gone, so the receipt says "approved counts removed with the files" |
| re-scan result | redaction_files.residuals and status |
| extraction and detector versions | the scan run's recorded versions |

A receipt covers the latest redaction run (as GET .../redactions does), or the run given as
?run_id=. One receipt per real status of redaction_files (redaction_service.py):

| Status | Receipt |
|---|---|
| verified | counts written per data type; in grey: "The re-scan of the copy found no approved value left and no new detection"; never "clean" or "safe" (P8, K10) |
| not_redacted | "Not written: the re-scan found values left"; the leftovers by kind (residual_detection, approved_value_left, worded as report_pdf.py:36-37), data type, place and count, and "N more places not listed" for residuals_not_listed (no data type or place, redaction_service.py:187); counts shown as "approved", not "written" |
| failed | its reason code in words; "Nothing was written"; counts shown as "approved" |
| queued or running | "In progress"; no counts written, no re-scan yet |
| file not in that run | 404 receipt_not_found |

A receipt is built from store rows that deletion keeps (redaction_files with its frozen counts and
residuals, approvals, runs), so a verified copy's receipt is the same after Delete Scan Files Now
and the retention sweep, with the file named "File N" as the Download Report already is (O1). Viewed in a panel beside the file and
downloadable as JSON and PDF; the PDF uses the W17 writer (standard fonts: a character outside
WinAnsi prints as "?", accepted; the JSON is exact). Opening or downloading a receipt is
recorded on the scan's timeline (receipt_viewed, actor), as the Redacted Log is
(routes.py:1664). New API: GET /v1/upload-scans/{id}/redactions/files/{file_id}/receipt[.pdf],
reviewer, as the Redacted Log.

**E3 Person lookup (W56).** An admin screen at /lookup over POST /v1/lookup: pick the data type
(from /v1/catalog), type the value, see where it is held (sources and counts) and which sources
await a rescan (no match there is not absence). A line says uploads are not searched (R6). The
value is sent in the request body only, cleared after every outcome (matches, none, or an
error), autocomplete off, never kept in the browser or the URL. Errors: 422 unknown_data_type
and 503 hmac_key_unavailable get error copy. Past lookups (GET /v1/lookups: who, data type,
match count) below.

**E4 Command palette (W57).** Cmd/Ctrl K opens a dialog listing pages, scans and sources by name,
filtered as you type; Enter goes there. Navigation only. It lists only what the person's role can
already read (scans from /v1/upload-scans, the newest 200 the API returns, with its "truncated"
note; sources from /v1/sources; admin pages only for admins), filtered in the browser; never
file contents or values. Shortcuts: g then o Overview, s Sources, c Scans,
f Findings, p Policies, x Redaction, r Reports, l Lookup (admins); ? lists them; all ignored while
focus is in a field.

**E5 Dark theme (W58).** The token file's dark set; follows prefers-color-scheme, with a switch
(light, dark, system) kept in localStorage as a per-viewer convenience inside try/catch; the app
renders without it.

### 5. Tests, per phase

| Phase | Tests |
|---|---|
| P1 | tokens: every text and highlight pair passes WCAG AA in both themes (unit test over tokens.css); the DS variable map: every mapped DS variable still exists in the vendored bundle (S1-A); check:bundle with the fonts (no inline script, no key); 375 px: no page scrolls sideways (prior learning sr-only-escapes-scroller); palette: role filtering, Enter navigates, shortcuts ignored while typing, focus trapped and restored; theme switch survives a throwing localStorage; reduced motion turns transitions off |
| P2 | existing vitest suites for each screen updated to the new structure, same behaviors; Configure: starts with pack EVERYTHING, shows "Looks for every built-in data type", custom types off, and Advanced still reaches packs, switches and custom types; a draft saved before the change (sessionStorage, setup.ts:44) restores the pack it was saved with, as drafts do today; e2e flow 1's GDPR-checked assertion (flows.spec.ts:32) becomes the EVERYTHING default; e2e flows 1-2b |
| P3 | viewer: j/k order, pages never shown before Show Original, Show Original still recorded, no value in the DOM before it; receipt: counts frozen at write (migration 0032) and unchanged after Delete Scan Files Now; a pre-0032 copy says "counts not recorded"; residuals_not_listed line; never a value (API and PDF), one case per status (verified grey wording, not_redacted leftovers, failed, in progress), 404 for a file not in the run, ?run_id=, survives file deletion as "File N", reviewer-only, receipt_viewed recorded; redaction style: a scan carrying an Advanced style shows it selected with Advanced open; e2e flows 3, 8, 9 |
| P4 | lookup: value only in the body, cleared after matches, none and each error, nothing in storage or URL, admin-only, the "uploads are not searched" line, sources awaiting a rescan shown; existing section suites; e2e flow 10 |

Every phase: pytest for new API routes (receipt), ruff, mypy, vitest, build, check:bundle,
Playwright, and screenshots of each changed screen in both themes for review.

Documents approved: D13 answer 2026-11-27, "Approve and continue" (these versions only; spec
review 3 scored 7/10 with its 7 fixes applied and not re-reviewed).

## Step 0I: What the implementer will hit

```
  HOUR 1 (foundations):   the DS spike first: which DS parts read CSS variables and which hard-code
                          (bundle.js var uses, 13 hex); the mono font package and the check:bundle
                          run; tokens.css light and dark with the AA test
  HOUR 2-3 (core logic):  the shell swap touches every page's outer markup (PageHeader replaces
                          the card header); keep each page's headings and roles so the vitest and
                          e2e selectors stay valid; Configure's EVERYTHING default and Advanced fold
  HOUR 4-5 (integration): the viewer (E1) over document?style= and the pages route without loading
                          pages before Show Original; the receipt API joins (approval_items to
                          occurrences) and its PDF; the palette's role filtering
  HOUR 6+ (polish/tests): both themes on every screen; 375 px; reduced motion; screenshots per phase
```

| Phase | Human team | CC + gstack |
|---|---|---|
| P0 look gate (O3) | ~2 days | ~1 hour plus your pick |
| P1 foundation, all app colors, palette, dark theme (W52, W57, W58) | ~2 weeks | ~6 hours |
| P2 most-seen screens (W53) | ~1.5 weeks | ~4 hours |
| P3 detection and redaction, viewer, receipt, migration 0032 (W54, W55) | ~2 weeks | ~6 hours |
| P4 sections and lookup (W59, W56) | ~1.5 weeks | ~4 hours |

Estimates doubled after the outside voice (finding 7): they include screenshots in both themes
and review of every phase.

Feasibility blockers: none found. Pending design choices left to the implementation (not scope):
exact accent and neutral values, icon set weights, the receipt's PDF layout.

## Review sections (Sections 1-11)

### Section 1: Architecture

```
  web/src/styles/tokens.css (NEW: light, dark) --maps--> DS CSS variables (web/src/ds, unchanged)
        |                                                     |
        v                                                     v
  shell/ Sidebar, TopBar (NEW) + Notices          DS Dialog, Table, Input, Select, Switch (reused)
        |                                                     |
        +--> components/ PageHeader, Section, EmptyState (NEW)|
        |    components/ CommandPalette (NEW, E4) -- reads --> GET /v1/upload-scans, /v1/sources
        |    components/ DocumentViewer (NEW, E1) -- reads --> GET .../files/{id}/document[?style=]
        |                                          (pages) --> GET .../pages/{n} only after Show Original
        +--> pages/ (15 restyled) ; pages/Lookup.tsx (NEW, E3) --> POST /v1/lookup, GET /v1/lookups
        +--> pages/ ScanResults, Redaction: ReceiptPanel (NEW, E2)
                                                 --> GET .../redactions/files/{f}/receipt[.pdf] (NEW)
  api/routes.py: receipt route (NEW) --> transform/receipt.py (NEW) --> store reads: approvals,
                 approval_items x occurrences, redaction_runs, redaction_files, scan_files, runs.versions
                 --> transform/report_pdf.py (reused, W17)
```

- **OK** boundaries: the only backend addition is one read route (E2); everything else is the web
  app over existing routes. No new state machine: the receipt reads redaction_files.status as the
  table in section 4 defines.
- **OK** security architecture: receipt route reviewer-only via the existing `_reviewer` check
  (routes.py:1637), as the Redacted Log; lookup admin and named-key as built; palette reads only
  lists the role already reads.
- **OK** rollback: per phase, revert the PR (minutes). One migration, in P3 (0032: a nullable
  JSON column on redaction_files, O1); reverting P3 leaves the column unused, harmless.
- **WARNING** coupling: the app tokens drive DS components through the DS's own CSS variables;
  a DS bundle upgrade can rename them. Mitigation: the P1 spike lists the variables used, and a
  unit test asserts each mapped variable still exists in the vendored bundle (S1-A, D14).
- Correction made: P5 (Inter already self-hosted). No decision needed.

### Section 2: Error and rescue map

```
  CODEPATH                         | WHAT CAN GO WRONG                 | RESULT
  ---------------------------------|-----------------------------------|-------------------------------
  receipt route                    | scan or file not found            | 404 scan_not_found / receipt_not_found
                                   | role below reviewer               | 403 role_required
                                   | store read fails                  | 500, logged with route and scan id only
                                   | PDF writer: non-WinAnsi name      | "?" in the PDF (accepted); JSON exact
  ReceiptPanel (web)               | 404 / 403 / network               | error copy in the panel; file list unaffected
  Lookup screen                    | 422 unknown_data_type             | error copy; value cleared
                                   | 503 hmac_key_unavailable          | error copy naming the missing key; value cleared
                                   | network failure                   | api_unreachable copy; value cleared
  CommandPalette                   | list fetch fails                  | pages still listed; a line says scans/sources
                                   |                                   | could not be loaded; never blank silently
  DocumentViewer                   | document fetch fails              | error copy with Retry (as today)
                                   | pages fetch fails after Show Orig | error copy; text view stays
  theme switch                     | localStorage throws               | system theme; no error shown (convenience)
  fonts                            | font file fails to load           | fallback stack (system sans / mono)
  DS spike                         | a DS part hard-codes colors       | wrapped or replaced (listed in P1)
```

No unrescued path: every failure is a visible message or a documented fallback. No catch-all is
introduced; the receipt route lets unexpected store errors surface as 500 with code only.

### Section 3: Security and threat model

| Threat | Likelihood | Impact | Mitigated? |
|---|---|---|---|
| Receipt leaks a value (counts, leftovers list) | Low | High | Yes: built from counts, data types, places and codes only; test asserts no value in JSON or PDF (P3 tests) |
| Receipt read by a viewer (IDOR across roles) | Med | Med | Yes: `_reviewer` check; uploads have no per-person ownership, same as every upload route |
| Lookup value kept in the browser (history, storage, autofill, URL) | Med | High | Yes: body only, cleared on every outcome, autocomplete off, no storage; test covers it |
| Lookup used to probe whether a person is held | Med | Med | As built: admin-only, named key, every lookup recorded (who, data type, count) |
| Palette shows names a role cannot read | Low | Med | Yes: lists only what the role's existing reads return |
| Upload names (typed by people) rendered in the palette | Low | Low | React escapes text; names already shown on Scans |
| New npm package for the mono font | Low | Low | @fontsource is already used for Inter; pinned in package-lock; static files only |
| Show Original reached by a keystroke by accident | Med | Med | Yes: no single-key shortcut for it (E1) |

No new secrets. No injection surface (no new query built from input; the receipt reads by IDs
already validated by existing routes' patterns). Audit: receipt_viewed and lookups recorded.

### Section 4: Data flow and interaction edge cases

```
  receipt:  GET (scan_id, file_id, run_id?) -> validate ids, reviewer -> read rows -> build counts
            -> JSON | PDF -> record receipt_viewed
     shadow: missing run -> latest; run without the file -> 404; queued/running -> "In progress";
             file names deleted -> "File N"; leftovers present -> not_redacted table
  lookup:   value (body) -> POST /v1/lookup -> matches + awaiting_rescan -> render counts -> clear field
     shadow: empty value -> button disabled (API also 422 on min_length); >500 chars -> 422 copy;
             unknown type -> 422 copy; no key -> 503 copy
```

| Interaction | Edge case | Handled? | How |
|---|---|---|---|
| Lookup Search | double click / Enter twice | Yes | button disabled while pending; one request, one audit row |
| Lookup | navigate away mid-request | Yes | the result is dropped on unmount; value already cleared from state |
| Palette | opened while a dialog is open | Yes | Cmd K ignored while another modal holds focus |
| Shortcuts | typing in a field, IME composition | Yes | ignored when focus is in an input/textarea/contenteditable or composing |
| Viewer j/k | file with no detections | Yes | keys do nothing; an empty-state line says none were found (grey, K10) |
| Viewer | very long file | Yes | same windowed rendering the side-by-side uses today (e2e 8b) |
| Receipt download | clicked twice | Yes | two downloads, two receipt_viewed rows (honest record) |
| Theme | changed while a page is open | Yes | tokens are CSS variables; no reload |
| Configure | a saved policy chosen, then Advanced edited | Yes | as today: the policy is a starting point |

### Section 5: Code quality

- **OK** fits patterns: pages keep their files; new shared pieces go to web/src/components and
  web/src/shell, as AccessibleDialog and Notices do today.
- **WARNING** duplication risk: today each page hand-builds its header card; PageHeader replaces
  them, so the restyle removes duplication rather than adding it. The receipt reuses
  report_pdf.py and the Redacted Log's reviewer check rather than new copies.
- **OK** no premature abstraction: no theming engine, no component library; one tokens file.
- Over-engineering watch: the palette stays a filtered list (no fuzzy-search dependency).

### Section 6: Tests

All tests are listed per phase in section 5 of the plan (carried from the approved documents;
no new verification scope added here).

```
  NEW THING              | TYPE           | HAPPY                    | FAILURE                   | EDGE
  tokens AA              | unit           | every pair >= 4.5 / 3    | a pair below fails        | both themes
  DS variable map        | unit           | each mapped var exists   | a renamed var fails       | -
  shell 375 px           | e2e            | no sideways scroll       | -                         | menu button
  palette                | vitest         | Enter navigates          | list fetch fails          | typing in field, role
  theme switch           | vitest         | system/light/dark        | storage throws            | reduced motion
  Configure default      | vitest + e2e 1 | EVERYTHING sent          | -                         | Advanced reaches all
  viewer                 | vitest + e2e 8 | j/k order                | fetch fails               | no detections; pages
                         |                |                          |                           | only after Show Original
  receipt API            | pytest         | verified counts          | 403, 404                  | not_redacted, failed,
                         |                |                          |                           | in progress, run_id,
                         |                |                          |                           | deleted files, no value
  receipt panel          | vitest + e2e 3 | shows status table row   | 404/403 copy              | grey wording
  lookup                 | vitest + e2e 10| matches shown            | 422, 503, network         | cleared; no storage/URL
```

Assertion checks: "no value in the receipt" is asserted by searching the JSON and PDF bytes for
every invented value in the fixture (rejects a leak; no_claim=none beyond protects). "Pages only
after Show Original" asserts no request to /pages before the click (rejects default loading;
no_claim=browser cache behavior). Flakiness: the palette and theme tests use no timers; e2e
screenshots are reviewed, not compared pixel by pixel.

### Section 7: Performance

- Fonts: one more woff2 (mono, latin subset, ~30-60 KB [estimated]); woff2 is already compressed,
  which matters because production serves without compression (prior learning
  bench-cache-and-compression). Measure from web/dist raw bytes at P1.
- Receipt: one scan's rows, bounded by the approval (indexed by approval_items(occurrence_id),
  migration 0004); no N+1 if approval_items join occurrences in one query.
- Palette: at most 200 scans + sources in memory, filtered in the browser.
- Viewer: unchanged data volume from today's document route.
No issues found beyond measuring the bundle at P1.

### Section 8: Observability

- Audit: receipt_viewed joins original_viewed and redacted_log_viewed on the scan timeline;
  lookups already recorded. Server logs for the receipt route carry route and code only (never
  names or values, CLAUDE.md).
- No frontend telemetry exists or is added. Debuggability of the UI rests on the e2e screenshots
  per phase.
No gaps for a UI restyle.

### Section 9: Deployment and rollout

- One migration: 0032 in P3 (nullable column, additive, no lock beyond SQLite's ALTER TABLE ADD
  COLUMN; apply with privacy-scan migrate before restarting). One PR per phase (rollout in section 3 of the plan); each verified locally (CI
  cannot run), merged, and the local app restarted.
- Risk window: none between old and new code (single web bundle per release).
- R5 changes what a default scan looks for; the W53 plan entry and Configure's line say so.
- Post-deploy check per phase: open each changed screen in both themes; run e2e.

### Section 10: Long-term trajectory

- Reversibility 4/5: visual changes revert cleanly; the receipt route and lookup screen are
  additive.
- Debt: two styling layers (DS bundle + app tokens) until the DS takes the hand-off (TODOS DT10);
  the variable-map test keeps the seam visible.
- After this: the skipped approach B (decision queue, regulation lens) can sit on the new shell
  without redoing the visual language.

### Section 11: Design and UX

```
  Sign in -> Overview --(New Scan)--> Upload Files -> Configure (Every data type | Advanced)
     -> Scan in Progress -> Scan Results --(Review)--> Detection Review (viewer, read-only)
                                    \--(Start Redaction Job)--> Style -> Preview -> Approve
                                                               -> Redacted files + receipts
  Rail: Overview, Sources, Scans, Findings, Policies, Redaction, Reports, Lookup (admin)
  Cmd K: any of the above by name
```

| Feature | Loading | Empty | Error | Success | Partial |
|---|---|---|---|---|---|
| Overview | skeleton rows | first-scan prompt in grey (no dashes) | error copy | totals | sources only |
| Viewer | skeleton lines | "No detections in this file" grey | Retry | shapes in place | long file windowed |
| Receipt | spinner in panel | - | 403/404 copy | per status table | in progress |
| Lookup | button busy | "No match in scheduled sources" + awaiting-rescan list | 422/503 copy | counts per source | some sources awaiting rescan |
| Palette | "Loading scans" line | "No match" | "Couldn't load scans" | list | pages only |

- **WARNING** AI-slop risk: "premium and precise" can drift into a generic Linear look-alike.
  Before P1, produce the visual direction as mockups of three screens (Overview, Configure,
  Detection Review) in both themes and pick one; recommended next skill: /plan-design-review,
  then /design-shotgun for variants.
- Accessibility: focus rings from tokens, AA contrast test, keyboard for the viewer and palette,
  44 px touch targets in the 375 px menu, reduced motion.
- Note: "Overview empty state: first-scan prompt" restates today's empty copy in the new look; it is
  not the dropped "first-run empty states" item (no new onboarding flow).

## currentDecision (R6) (answered: A, see ledger)
Commitment comparison:

| Commitment | Source/approval or pending | Current | A | B |
|---|---|---|---|---|
| Lookup screen (E3) | E3 approved | none | /lookup over /v1/lookup | same |
| Where it searches | pending | scheduled sources (P11) | sources; the screen says uploads are not searched | sources and upload scans still holding files |
| Backend work | pending | none | none | a fingerprint match over upload findings, kept to K8/K15 rules, with tests |
| Uploads follow-up | pending | none | TODOS.md entry | in this plan |

Question: D12 — R6: Should the person lookup also search uploads in this plan?
Header: Lookup scope
A) Sources now, uploads deferred (recommended)
Screen searches scheduled sources and says plainly uploads are not searched; uploads go to TODOS.md. Effort S, risk low. ✅ Ships on the API as built ✅ Honest about its reach on screen ❌ A person's data in an upload not yet deleted is not found
B) Add uploads in this plan
Extend the lookup to upload scans still holding files. Effort L, risk medium. ✅ One answer covers everything held ✅ Closes the gap before anyone relies on the screen ❌ Backend work on how upload findings are fingerprinted, outside a UI plan

## currentDecision (R5) (answered: A, see ledger)
Commitment comparison:

| Commitment | Source/approval or pending | Current | A | B | C |
|---|---|---|---|---|---|
| Packs and switches | R3 approved | on the main path | under Advanced | under Advanced | under Advanced |
| What a scan looks for by default | pending | GDPR pack: 63 of 79 types | every data type (79), Balanced | GDPR pack, as today | the last saved policy the person used, else GDPR |
| Sensitive and credentials types | pending | 15 of 16 sensitive on, credentials off (GDPR) | all on (sensitive stay review-only) | as today | per the policy |
| What the main path shows | pending | the pack grid | "Every data type" and Start | "GDPR (63 types)" and Start | the policy's name and Start |

Question: D11 — R5: Once the regulation packs fold under Advanced, what should a scan look for by default?
Header: Default scan
A) Every data type (recommended)
All 79 types, Balanced; packs and switches under Advanced. Effort S, risk low. ✅ Detection needs no regulation; nothing is missed by default ✅ The main path has one clear choice ❌ More findings to review, including credentials and sensitive types (review-only)
B) Keep GDPR as the default
The 63 GDPR types, as today, shown by name. Effort S, risk low. ✅ Same results as today; no surprise for current users ✅ Simple to explain ❌ Implies GDPR applies, which a pack never establishes (P9)
C) The last policy used
The person's last saved policy, else GDPR. Effort S, risk medium. ✅ Matches each organisation's own choice ✅ Saved policies already exist ❌ Hidden state: two people can get different defaults

## Outside voice (native fallback)

Codex was ready but sending the plan to it was refused by this session's permission check, so no
external review ran (outside coverage: unavailable). The bounded in-session fallback (Plan agent,
read-only, finished inside its five-minute timer) returned 7 findings, all checked against code:

| # | Severity | Finding | Disposition |
|---|---|---|---|
| 1 | Critical | Receipt counts come from approval_items and occurrences, which finish_delete removes (store.py:3514) | O1, D15: counts frozen at write time (migration 0032) |
| 2 | High | Dark theme in P1 over 49 hard-coded app.css colors | O2, D16: all converted in P1; E5 effort M |
| 3 | Medium | R5 breaks e2e flow 1's GDPR assertion; restored drafts unspecified | fixed in P2 tests: assertion changes with R5 (required regression); drafts restore what was saved, as today |
| 4 | Medium | residuals_not_listed (no data type or place) not covered | fixed: "N more places not listed" line and test |
| 5 | Medium | No gate on the visual direction | O3, D17: P0 mockup gate |
| 6 | Low | Spec review 3's fixes never re-reviewed | noted; finding 1 was among them and is now fixed; the eng review is the next check |
| 7 | Low | Estimates understate review load | fixed: estimates doubled |

Remaining disagreement: none.

Approval readiness: PASS. Checked rows and answers: R1 (D1), R2 (D2), R3 (D3), R4 (D4), E1 (D6),
E2 (D7), E3 (D8), E4 (D9), E5 (D10), R5 (D11), R6 (D12, uploads deferred), documents (D13),
S1-A (D14), O1 (D15), O2 (D16), O3 (D17). Settled fixes applied without new behavior: spec
reviews 1-3 corrections, P5 font correction, outside-voice findings 3, 4, 6, 7. Mode D5.

## Reality rows

REALITY: premise-table pass 12 premises, all with receipts, unverified=0 (P5 corrected in Section 1) docs/plans/2026-11-27-ui-redesign-plan.md:30
REALITY: already-done pass no commits on main since 2026-11-27 touch web/src/styles, shell or components web/src/styles/app.css:4
REALITY: surface-check pass /v1/lookup, /v1/lookups, files/{id}/document, pages/{page}, /redactions exist; receipt route is new src/pii_app/api/routes.py:2049
REALITY: binding-decisions pass K1, K6, K10, K19 and the 2026-11-14 eng decisions are kept; nothing overruled returns docs/plans/2026-11-21-web-design-completion-plan.md:22
REALITY: numbers pass 79 types, 10 packs, 8 styles, 49 app.css colors, 13 DS hex measured; font size estimated web/src/styles/app.css:1
REALITY: deferred-asks pass no linked issue; the user's asks are all addressed or recorded (uploads lookup deferred) TODOS.md:1
REALITY: pr-count pass no ship policy; default one PR per wave, matching one PR per phase docs/plans/2026-11-27-ui-redesign-plan.md:1

## NOT in scope

- Deferred: person lookup over uploads (R6, D12) → TODOS.md.
- Rejected: approach B, a queue of decisions as home and the regulation as a lens (D4); approach C, a
  rebuild (D4); compact density, first-run empty states, animated progress rows, a notices bell
  (never approved, removed after spec review 1).

## What already exists (reused)

- Inter self-hosted (@fontsource-variable/inter); the DS dialogs, tables, inputs, select, switch.
- Routes: document and pages (W33, W40, W45), redactions and Redacted Log (W13), lookup and lookups
  (gap E2), the EVERYTHING pack (catalog.py:239), the W17 PDF writer, `_reviewer` and audit events.
- Masked display names (routes.py:1355); results_snapshot for counts after deletion (not per file).

## Dream state delta

After this plan: one calm visual language in both themes, the strengths visible (viewer, receipts),
the required lookup task on screen, keyboard navigation. Still short of the 12-month ideal: no
decision queue (approach B skipped), lookup without uploads, the DS hand-off (DT10) pending.

## Error and rescue registry

As Section 2's table: 15 failure rows, every one rescued with visible copy or a documented
fallback; 0 critical gaps.

## Failure modes registry

```
  CODEPATH              | FAILURE MODE                  | RESCUED? | TEST? | USER SEES?            | LOGGED?
  receipt route         | file not in run               | Y        | Y     | 404 copy              | code only
  receipt route         | files deleted                 | Y (O1)   | Y     | same receipt, File N  | receipt_viewed
  receipt route         | pre-0032 copy                 | Y        | Y     | "counts not recorded" | -
  receipt PDF           | non-WinAnsi name              | Y (accepted "?") | Y | "?" in PDF, JSON exact | -
  lookup                | 422 / 503 / network           | Y        | Y     | error copy, cleared   | lookups (API)
  palette               | list fetch fails              | Y        | Y     | pages only + note     | -
  viewer                | fetch fails                   | Y        | Y     | Retry                 | -
  theme                 | storage throws                | Y        | Y     | system theme          | -
  DS variable renamed   | silent color revert           | Y (S1-A) | Y     | test fails in dev     | -
  dark mode, old screen | unconverted color             | Y (O2)   | Y     | none (all converted)  | -
```

0 rows with RESCUED=N, TEST=N and silent: 0 critical gaps.

## Scope expansion decisions

Accepted: E1 viewer, E2 receipt, E3 lookup, E4 palette, E5 dark theme. Deferred: lookup over uploads.
Skipped: approach B, approach C, four unapproved delight items. Full record:
~/.gstack/projects/ajitbubu-privacy-classifier/ceo-plans/2026-11-27-ui-redesign.md

## Diagrams

Architecture (Section 1), data flows with shadow paths (Section 4), error flow (Section 2), user
flow (Section 11), and:

```
  RECEIPT STATE (from redaction_files.status; read-only, no transitions made here)
  queued/running --> verified      : counts frozen at write (0032), re-scan clean wording (grey)
                 \-> not_redacted  : leftovers listed, counts "approved"
                 \-> failed        : reason code, "Nothing was written"
  any state --(Delete Scan Files Now / retention)--> same receipt, file named "File N"
  impossible: verified without written_counts after 0032 (the writer sets both in one update)

  DEPLOY PER PHASE                       ROLLBACK
  build + checks locally                 revert the phase PR
    -> merge PR                            -> rebuild web
    -> (P3 only) privacy-scan migrate      -> restart app (0032 column stays, unused)
    -> restart app -> open changed screens in both themes
```

## Stale diagram audit

Files this plan touches with ASCII diagrams: src/pii_app/jobs/scheduler.py header (unchanged by
this plan); no diagram in web/src describes layout. None stale.

## Implementation Tasks
Synthesized from this review's findings. Each task derives from a specific finding above. Run with
Claude Code or Codex; checkbox as you ship. Effort ratios: features ~30x, tests ~50x.

- [x] **T1 (P1, human: ~2d / CC: ~1h)** — design — P0 look gate: mockups of Overview, Configure, Detection Review, light and dark, variants; user picks (done: look C chosen, PR #68)
  - Surfaced by: Outside voice 5 (O3, D17)
  - Files: to be determined (design artifacts)
  - Verify: the user's pick recorded in the W52 plan entry
- [x] **T2 (P1, human: ~2w / CC: ~6h)** — web — P1 foundation: tokens light/dark, all 49 app.css colors, mono font, shell, primitives, palette, theme switch (done: P1 foundation, PR #68)
  - Surfaced by: Sections 1, 11; O2; E4; E5
  - Files: web/src/styles/tokens.css, web/src/styles/app.css, web/src/shell/*, web/src/components/*, web/package.json
  - Verify: cd web && npm test && npm run build && npm run check:bundle; AA and DS-variable tests; 375 px e2e
- [x] **T3 (P1, human: ~1.5w / CC: ~4h)** — web — P2 most-seen screens with R3 folding and the R5 default (done: P2, PR #70)
  - Surfaced by: R3, R5; outside voice 3
  - Files: web/src/pages/{Overview,RunningScans,Upload,Configure,ScanProgress,ScanResults}.tsx, web/src/setup.ts, web/e2e/flows.spec.ts
  - Verify: npm test; npx playwright test (flows 1-2b)
- [x] **T4 (P1, human: ~2w / CC: ~6h)** — web + api — P3 viewer, redaction screens, receipt API with migration 0032 (done: P3 viewer, receipts, migration 0032, PR #71)
  - Surfaced by: E1, E2, O1; outside voice 1, 4
  - Files: web/src/components/DocumentViewer.tsx, web/src/pages/{DetectionReview,RedactionStyle,RedactionPreview,RedactionSideBySide,Redaction}.tsx, src/pii_app/api/routes.py, src/pii_app/transform/receipt.py, src/pii_app/store/store.py, src/pii_app/store/migrations/versions/0032_*.py
  - Verify: pytest; ruff; mypy; npm test; playwright flows 3, 8, 9
- [x] **T5 (P1, human: ~1.5w / CC: ~4h)** — web — P4 section screens and the lookup screen (done: P4 sections and lookup, PR #72)
  - Surfaced by: E3, R6
  - Files: web/src/pages/{Sources,Findings,Policies,Reports,RedactedLog}.tsx, web/src/pages/Lookup.tsx, web/src/App.tsx
  - Verify: npm test; playwright flow 10; lookup storage/URL test

## Completion summary

```
  +====================================================================+
  |            MEGA PLAN REVIEW — COMPLETION SUMMARY                   |
  +====================================================================+
  | Mode selected        | SCOPE EXPANSION                             |
  | System Audit         | 15 screens of stacked cards; packs first;   |
  |                      | DS vendored; Inter already self-hosted      |
  | Step 0               | restyle (R4), premium (R1), own language    |
  |                      | (R2), hide not delete (R3), 5 extras        |
  | Section 1  (Arch)    | 2 issues found (DS seam, P5 correction)     |
  | Section 2  (Errors)  | 15 error paths mapped, 0 GAPS               |
  | Section 3  (Security)| 8 threats, 0 High unmitigated               |
  | Section 4  (Data/UX) | 9 edge cases mapped, 0 unhandled            |
  | Section 5  (Quality) | 1 issue found (header duplication removed)  |
  | Section 6  (Tests)   | Diagram produced, 0 gaps                    |
  | Section 7  (Perf)    | 0 issues found (measure fonts at P1)        |
  | Section 8  (Observ)  | 0 gaps found                                |
  | Section 9  (Deploy)  | 1 risk flagged (migration 0032 in P3)       |
  | Section 10 (Future)  | Reversibility: 4/5, debt items: 1           |
  | Section 11 (Design)  | 1 issue (generic-look risk → P0 gate)       |
  +--------------------------------------------------------------------+
  | NOT in scope         | written (6 items)                           |
  | What already exists  | written                                     |
  | Dream state delta    | written                                     |
  | Error/rescue registry| 15 rows, 0 CRITICAL GAPS                    |
  | Failure modes        | 10 total, 0 CRITICAL GAPS                   |
  | TODOS.md updates     | 1 item (lookup over uploads)                |
  | Scope proposals      | 5 proposed, 5 accepted                      |
  | CEO plan             | written                                     |
  | Outside voice        | codex unavailable (permission); native      |
  |                      | fallback completed, 7 findings, 7 resolved  |
  | Lake Score           | N/A (no coverage-scored questions)          |
  | Diagrams produced    | 7 (architecture, data flow, error, user     |
  |                      | flow, receipt state, deploy, rollback)      |
  | Stale diagrams found | 0                                           |
  | Unresolved decisions | 0                                           |
  | Reality rows         | 7/7 rows (PLAN_REALITY below), 0 unverified |
  +====================================================================+
```

### Unresolved Decisions

None.

PLAN_REALITY: phase=ceo rows=7/7 missing=none unverified=0 verdict=complete

## Eng review (/plan-eng-review, 2026-11-28)

Target: docs/plans/2026-11-27-ui-redesign-plan.md (CEO-cleared 2026-11-27). Report file: this plan.

### Scope record

feature answers: none proposed (the CEO review settled scope; no cuts asked); structure: A
"Original arrangement" (eng D1, 2026-11-28); accepted scope: the plan's features unchanged, built
as new files: web/src/styles/tokens.css, shell/Sidebar.tsx, shell/TopBar.tsx,
components/PageHeader.tsx, components/Section.tsx, components/EmptyState.tsx,
components/CommandPalette.tsx, components/DocumentViewer.tsx, components/ReceiptPanel.tsx,
pages/Lookup.tsx, src/pii_app/transform/receipt.py, migration 0032; the replaced components are
retired in the same phase PR that replaces them (Rail.tsx in P1; SideBySide.tsx and PageView.tsx
in P3), and DocumentViewer takes over every existing original path unchanged: DetectionReview's
Show Original (fileDocument original, DetectionReview.tsx:202-211), RedactionSideBySide's
(RedactionSideBySide.tsx:307) and PageView's page fetch, which records original_viewed when a page
loads (PageView.tsx:85-104) and is shown only after Show Original; it also keeps PageView's
"After" black-box page for PDFs and images (RedactionSideBySide.tsx:282). Pending remedies: none.
(Corrected after the outside voice: an earlier draft said PageView held the single Show Original path.)
Scope Challenge result: scope accepted as-is.

### Scope Challenge findings

1. [INFORMATIONAL] (confidence: 9/10) web/src/components/SideBySide.tsx, PageView.tsx: the
   viewer and audited page view the plan replaces already exist (W38, W40, W45, W15). Under D1
   they are retired in the replacing PR so there is never a second path to originals.
   Disposition: accepted under D1's scope (retire once replaced).
2. [INFORMATIONAL] (confidence: 9/10) tests/unit/test_upload_api.py
   test_the_route_list_covers_every_v1_route: the receipt routes (JSON and .pdf) must join
   ROUTES_NEEDING_A_KEY, and test_spec_traceability needs W52-W59 in the web plan before code
   cites them. Disposition: required proof of approved E2 and the W-number rule; carried.
3. [INFORMATIONAL] (confidence: 8/10) src/pii_app/store/store.py:3304 record_redaction_file:
   written_counts (O1) is written in the same update that records status, so a verified row
   never lacks its counts after 0032. Disposition: required by O1's contract; carried.

### 1. Architecture

Design-twice: the plan adds modules (DocumentViewer, CommandPalette, receipt.py). Shape A (chosen,
D1): new components, old retired. Shape B (offered): extend SideBySide/PageView and Rail. Depth:
B hid the same behavior behind the existing interfaces; A was chosen for a clean start, with the
same-PR retirement keeping one owner for the original-view rule. Red flags screened:
- Two ways to do one task: closed by same-PR retirement (finding 1).
- Hand-synced list: the palette's page list and the sidebar's sections would be two lists. Fix
  (required for E4 correctness, not new scope): the palette reads the sidebar's section array
  (one exported list), so a new section appears in both.
- Information leakage: receipt wording for leftover kinds lives in report_pdf.py:36-37; receipt.py
  imports that map rather than copying it.
No other flags.

Findings:
- [INFORMATIONAL] (confidence: 8/10) web/src/shell/Rail.tsx: the sections list is defined in
  Rail; Sidebar and CommandPalette must share one exported list. Disposition: carried as E4
  correctness (one list).
- [INFORMATIONAL] (confidence: 8/10) src/pii_app/transform/report_pdf.py:36: leftover-kind
  wording reused by receipt.py, not duplicated. Disposition: carried.
Production failure per new path: receipt route store error → 500 code-only (Section 2 map);
palette list failure → pages only; lookup errors → copy. Distribution: no new artifact; the
built UI ships in the same image.

### 2. Code quality

- [INFORMATIONAL] (confidence: 7/10) web/src/pages/*: every page hand-builds its header card;
  PageHeader replaces them in each phase, removing duplication. Disposition: part of the restyle.
- Shared-code rubric: no new extraction beyond the plan's components; the palette/sidebar list
  and the leftover wording are reuse of existing single sources.
No other issues found.

### 3. Tests

Framework: pytest (Python), vitest and Playwright (web), per CLAUDE.md "Commands".

```
CODE PATHS                                         USER FLOWS
[+] transform/receipt.py + receipt route            [+] Reviewer opens a receipt
  ├── [GAP→planned] verified: frozen counts           ├── [GAP→planned] [→E2E] Scan Results → receipt (flow 3)
  ├── [GAP→planned] not_redacted + not_listed         └── [GAP→planned] after Delete Scan Files Now
  ├── [GAP→planned] failed / in progress / 404      [+] Admin lookup
  ├── [GAP→planned] pre-0032 "not recorded"           ├── [GAP→planned] [→E2E] match / none (flow 10)
  └── [GAP→planned] viewer role 403, no value         └── [GAP→planned] 422 / 503 / network, value cleared
[+] store.record_redaction_file (+written_counts)   [+] Reviewer steps detections
  └── [GAP→planned] counts set with status            ├── [GAP→planned] [→E2E] j/k (flow 8)
[+] migration 0032                                   └── [GAP→planned] no /pages request before Show Original
  └── [★★★ TESTED] metadata vs migrations (test_store) [+] Palette
[+] DocumentViewer                                    ├── [GAP→planned] Enter navigates; role filter
  └── [GAP→planned] original_viewed recorded          └── [GAP→planned] keys ignored while typing
[+] tokens.css                                      [+] Theme switch
  ├── [GAP→planned] AA pairs both themes              └── [GAP→planned] storage throws → system
  └── [GAP→planned] DS variable map (S1-A)          [+] Configure default
[+] existing screens restyled                         └── [GAP→planned] [→E2E] EVERYTHING (flow 1 updated)
  └── [★★★ TESTED] existing vitest + e2e flows 1-10, updated to new structure (regression contract)

COVERAGE: planned tests cover every new path; existing behavior protected by the current suites
QUALITY: regression contract = same behaviors, structure-only selector updates
```

Regression rule: existing behavior at risk is every restyled screen; the approved contract
(documents D13, phase tests) is "existing vitest suites and e2e flows updated to the new
structure, same behaviors". Carried, no question needed. Tests made obsolete: SideBySide and
PageView unit tests retire with their components in P3, their cases moved to DocumentViewer's
suite (the original_viewed and no-default-pages cases must survive).

Value cards (critical paths):
- Value: protects=a verified receipt keeps its counts after Delete Scan Files Now; fails_when=counts read from approval_items again; why_new=no receipt exists; seam=none; no_claim=none beyond protects
- Value: protects=no /pages request before Show Original; fails_when=DocumentViewer prefetches pages; why_new=PageView test retires in P3; seam=none; no_claim=browser cache behavior
- Value: protects=lookup value never stored or in URL; fails_when=value kept in state, storage or query; why_new=no lookup screen exists; seam=none; no_claim=browser autofill outside the app

### 4. Performance

- Receipt after 0032 reads one redaction_files row and the approval/run rows by id; before 0032
  the approved-count join uses ix_approval_items_occurrence (store.py:441) and
  ix_occurrences_file_entity (store.py:371). One scan's rows, bounded by its approval.
- Palette: up to 200 scans plus sources, filtered client-side; no per-keystroke request.
- DocumentViewer: same document payload as today's route; long files render whole, as SideBySide
  does today (SideBySide.tsx:64-74; e2e 8b "shown whole"). No windowing exists or is added
  (corrected after the outside voice).
No issues found.

### Outside voice (native fallback, eng)

Codex not re-attempted: sending the plan to it was refused by this session's permission check
during the CEO review. The bounded in-session fallback (Plan agent, finished inside its timer)
returned 12 findings; 1, 5, 8 and 9 re-checked here (store.py:786, flows.spec.ts:465,
ds/tokens.css:158, app.css color count).

| # | Sev | Finding | Disposition |
|---|---|---|---|
| 1 | Critical | Reverting P3 after 0032 fails startup (store.py:786); no downgrade command | E-O1, eng D2: add `privacy-scan migrate --to <revision>` with a confirmation flag; test 0032 up, down, up; P3 rollback uses it |
| 2 | High | Show Original lives in three places; PageView also draws the After page | factual correction in the scope record; DocumentViewer carries all three paths and the After page (regression: existing behavior kept) |
| 3 | High | Single-column viewer vs e2e 8, 8b, 9 two-region assertions | E-O3, eng D3: single column in Detection Review only; e2e 8/8b two-region and line-for-line assertions replaced by viewer assertions (shapes in place, j/k, audited Show Original, long file whole); the redaction side-by-side and e2e 9 unchanged |
| 4 | Medium | No windowed rendering exists | factual correction: long files render whole, as today |
| 5 | Medium | e2e 10 is rail navigation, and retiring Rail breaks its locator | P1 updates flow 10 to the Sidebar's landmark; a new e2e flow covers the lookup (P4); the plan's "e2e flow 10" for lookup corrected to "new lookup flow" |
| 6 | Medium | not_redacted and failed counts vanish after deletion | E-O6, eng D4: record_redaction_file freezes per-type counts for every status, labelled written (verified) or approved (not_redacted, failed) |
| 7 | Medium | Receipt versions are the detection scan's, not the verifying re-scan's | E-O7, eng D5: redaction_runs.versions in migration 0032, set when the run starts; receipt shows both; older runs "not recorded" |
| 8 | Medium | The DS already has `[data-theme="dark"]` | the theme switch sets the DS's own `data-theme` attribute so DS and app tokens switch together; the DS spike runs before P0's mockups |
| 9 | Medium | app.css has ~97 color values (60 distinct) plus white/black, not 49 | correction: O2 converts all of them; E-O9, eng D6: a unit test fails on any raw hex, rgb()/hsl() or named color in app.css outside tokens.css (allows transparent, currentColor, inherit) |
| 10a | Medium | No copy for 403 named_actor_required (routes.py:1782) | carried: error copy says lookups need a person's own key, not the shared key |
| 10b | Medium | Matches carry status and suppressed | E-O10, eng D7: per-source counts include only status current and not suppressed; other matches listed below with their status words; awaiting-rescan still flagged |
| 11 | Low | receipt_viewed must join SCAN_EVENTS (store.py:283), types.ts and ScanProgress's timeline; failed reason codes need wording | carried into T4's files |
| 12 | Low | P1 too big to revert in parts | E-O12, eng D8: the command palette ships as its own PR (P1b) right after P1; dark theme stays in P1 |

### Eng decision ledger

| ID and owner | Contract and evidence | Current | Proposed | Status | Exact approval and scope |
|---|---|---|---|---|---|
| D1-structure (user) | File arrangement | Original arrangement: 12 new files, old components retired in the replacing PR | | approved | eng D1 2026-11-28 "Original arrangement" |
| E-O1 (user) | P3 rollback with 0032 | `privacy-scan migrate --to <revision>` with a confirmation flag; up/down/up test | | approved | eng D2 "Add a downgrade command" |
| E-O3 (user) | Viewer's intended behavior changes | single column in Detection Review; e2e 8/8b replaced; side-by-side and e2e 9 kept | | approved | eng D3 "Single column in review only" |
| E-O6 (user) | Counts for every receipt status | frozen for every status, labelled written or approved | | approved | eng D4 "Freeze approved counts too" |
| E-O7 (user) | Verification versions | redaction_runs.versions in 0032; receipt shows detection and verification versions | | approved | eng D5 "Record re-scan versions" |
| E-O9 (user) | Raw color guard | unit test over app.css | | approved | eng D6 "Add the guard test" |
| E-O10 (user) | Lookup counting | current, not suppressed, first; others listed with status | | approved | eng D7 "Current first, others listed" |
| E-O12 (user) | P1 split | palette as P1b, its own PR | | approved | eng D8 "Palette separate" |

Approval readiness: PASS. Checked rows: CEO R1-R6, E1-E5, S1-A, O1-O3 (D1-D17 of the CEO
review); eng D1-structure, E-O1, E-O3, E-O6, E-O7, E-O9, E-O10, E-O12 (eng D1-D8). Settled
without new behavior: findings 2, 4, 5, 8, 10a, 11 and the scope-challenge findings 1-3.

### Eng required outputs

REALITY: premise-table pass CEO premises plus eng corrections (Show Original paths, windowing, color count), unverified=0 docs/plans/2026-11-27-ui-redesign-plan.md:30
REALITY: already-done pass nothing on main since 2026-11-27 builds any of this web/src/components/SideBySide.tsx:1
REALITY: surface-check pass named routes and functions read: record_redaction_file, _check_schema, _reviewer, SCAN_EVENTS; migrate has no downgrade src/pii_app/cli.py:91
REALITY: binding-decisions pass every CEO decision kept; eng D3 narrows E1 to Detection Review by user answer docs/plans/2026-11-27-ui-redesign-plan.md:1
REALITY: numbers pass app.css colors re-counted (~97 values, 60 distinct); file counts from the scope record web/src/styles/app.css:1
REALITY: deferred-asks pass no linked issue TODOS.md:1
REALITY: pr-count finding 5 PRs (P1, P1b, P2, P3, P4) instead of 4; the extra PR is the palette, approved in eng D8 docs/plans/2026-11-27-ui-redesign-plan.md:1

PLAN_REALITY: phase=eng rows=7/7 missing=none unverified=0 verdict=complete

NOT in scope (eng): windowed rendering of long files (not existing, not added); everything the
CEO review deferred or rejected.

What already exists: SideBySide, PageView, Rail, AppShell, detections.ts helpers, report_pdf
wording map, `_reviewer`, the e2e flows 1-10, migration metadata test (test_store).

Diagrams: system architecture (Section 1 of the CEO review, files per D1), test coverage
(Section 3 above), receipt state and deploy/rollback (CEO outputs; rollback now: revert PR →
`privacy-scan migrate --to 0031 --yes` → restart).

Failure modes added by the eng review: rollback after 0032 (rescued by E-O1, tested); stale
dark-theme attribute mismatch (rescued by using the DS attribute, tested in P1); raw color
regressions (E-O9 test). 0 critical gaps.

Worktree parallelization: phases are sequential (each builds on P1's tokens and shell); within
P3 the receipt API (Python) and the viewer (web) can be built in parallel and merged in one PR.

## Implementation Tasks (eng)

- [x] **ET1 (P1, human: ~4h / CC: ~20min)** — cli — `privacy-scan migrate --to <revision>` with a confirmation flag (done: PR #71 (8cbd076))
  - Surfaced by: Outside voice 1 (E-O1, eng D2)
  - Files: src/pii_app/cli.py, src/pii_app/store/store.py, tests/integration/test_store.py
  - Verify: pytest: 0032 upgrade, downgrade to 0031, upgrade again; refusal without the flag
- [x] **ET2 (P1, human: ~1d / CC: ~30min)** — api — migration 0032: redaction_files.counts (per type, labelled written/approved) and redaction_runs.versions; record_redaction_file freezes counts for every status (done: PR #71)
  - Surfaced by: O1, E-O6, E-O7
  - Files: src/pii_app/store/migrations/versions/0032_*.py, src/pii_app/store/store.py, src/pii_app/transform/redaction_service.py
  - Verify: pytest: counts unchanged after Delete Scan Files Now for verified, not_redacted, failed; versions recorded at run start
- [x] **ET3 (P1, human: ~1d / CC: ~30min)** — api — receipt route (JSON, PDF), receipt_viewed in SCAN_EVENTS, reason-code wording (done: PR #71)
  - Surfaced by: E2, finding 11
  - Files: src/pii_app/api/routes.py, src/pii_app/transform/receipt.py, src/pii_app/transform/report_pdf.py, src/pii_app/store/store.py, web/src/api/types.ts, web/src/pages/ScanProgress.tsx, tests/unit/test_upload_api.py
  - Verify: pytest per status, 403, 404, no value in JSON/PDF; route list test
- [x] **ET4 (P1, human: ~1.5d / CC: ~1h)** — web — DocumentViewer carrying all three original paths and the After page; retire SideBySide and PageView; e2e 8/8b replaced (done: PR #71)
  - Surfaced by: findings 2, 3 (E-O3)
  - Files: web/src/components/DocumentViewer.tsx, web/src/pages/DetectionReview.tsx, web/src/pages/RedactionSideBySide.tsx, web/e2e/flows.spec.ts
  - Verify: vitest: no /pages request before Show Original, original_viewed recorded, After page; playwright 8, 8b (new assertions), 9 unchanged
- [x] **ET5 (P1, human: ~2h / CC: ~10min)** — web — theme switch on the DS data-theme attribute; raw color guard test; e2e 10 Sidebar locator (done: PR #68 (cd846ab))
  - Surfaced by: findings 5, 8, 9 (E-O9)
  - Files: web/src/shell/TopBar.tsx, web/src/styles/app.css, web/src/styles/tokens.test.ts, web/e2e/flows.spec.ts
  - Verify: vitest guard fails on an injected raw color; playwright flow 10
- [x] **ET6 (P2, human: ~2h / CC: ~10min)** — web — lookup: named_actor_required copy, current-first counting, new lookup e2e flow (done: PR #72)
  - Surfaced by: finding 10 (E-O10)
  - Files: web/src/pages/Lookup.tsx, web/src/copy/errors.ts, web/e2e/flows.spec.ts
  - Verify: vitest per status group; playwright new lookup flow
- [x] **ET7 (P2, human: ~1d / CC: ~1h)** — web — command palette as its own PR (P1b) (done: PR #69)
  - Surfaced by: finding 12 (E-O12)
  - Files: web/src/components/CommandPalette.tsx, web/src/shell/Sidebar.tsx
  - Verify: vitest palette suite; one shared sections list

### Eng completion summary

- Scope Challenge: scope accepted as-is; structure A (eng D1)
- Architecture: 2 findings (one sections list; reuse leftover wording); design-twice recorded
- Code quality: 1 finding (header duplication removed by PageHeader)
- Tests: diagram produced; every new path has a planned test; regression contract kept, with the
  intended Detection Review change (eng D3); test plan artifact written
- Performance: no issues (indexes exist; no windowing claimed)
- Outside voice: codex unavailable (permission, not re-attempted); native fallback completed, 12
  findings, 12 resolved (7 by decision, 5 by settled fixes)
- Unresolved decisions: 0; critical gaps: 0

## GSTACK REVIEW REPORT

| Review | Trigger | Why | Runs | Status | Findings |
|--------|---------|-----|------|--------|----------|
| CEO Review | `/plan-ceo-review` | Scope & strategy | 1 | CLEAR | 5 proposals, 5 accepted, 1 deferred |
| Outside Review | codex (blocked by permission), native Plan fallback | Independent 2nd opinion | 2 | unavailable (native fallbacks completed) | CEO 7 findings, 7 resolved; Eng 12 findings, 12 resolved; 0 unresolved (native) |
| Eng Review | `/plan-eng-review` | Architecture & tests (required) | 1 | CLEAR | 17 issues, 0 critical gaps |
| Design Review | `/plan-design-review` | UI/UX gaps | 0 for this plan | — | prior run 2026-11-14, stale |
| DX Review | `/plan-devex-review` | Developer experience gaps | 0 | — | — |

- **OUTSIDE COVERAGE:** codex, plan-review phase (CEO and Eng): unavailable, the session's permission check refused sending the plan to the outside service; native Plan-agent fallbacks completed within their timers (CEO 7 findings, Eng 12 findings), all resolved; no completed external review.
- **VERDICT:** CEO + ENG CLEARED — ready to implement (start with P0, the look gate).

NO UNRESOLVED DECISIONS
