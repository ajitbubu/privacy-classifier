---
# gstack: design-md-format=spec
name: ID-PRIVACY AI Data Discovery
description: "The Data Safeguard design system as the AI Data Discovery canvas draws it: a navy icon rail, white rounded cards on a grey page, Inter, one blue for actions, and coverage beside every count."
source: "AI Data Discovery canvas (claude.ai artifact 1kckusjZYSFaDbV8yTHiT7), page Original Design, for layout, components and look; its Sentinel Revamp page for the five personas, their flows and the section names. Connectors (Sources, Add Source) stay as built."
colors:
  page: "#F8F8FA"
  surface: "#FFFFFF"
  text: "#10182A"
  text-muted: "#092339"
  text-faint: "#646F85"
  rule: "#E1E4EB"
  primary: "#086DE8"
  on-primary: "#FFFFFF"
  accent: "#DEEDFF"
  accent-ink: "#0048A6"
  highlight: "#F0F7FF"
  destructive: "#E7000B"
  success: "#148019"
  warning: "#C33F00"
  warning-ink: "#A43100"
  rail: "#0D1120"
  rail-text: "#F8F8FA"
  rail-active: "#65A7FA"
  ring: "#65A7FA"
  page-dark: "#08090B"
  surface-dark: "#10182A"
  text-dark: "#F8F8FA"
  text-muted-dark: "#8D99B0"
  rule-dark: "#24272A"
  destructive-dark: "#FC5950"
  success-dark: "#1EC279"
  warning-dark: "#F98F3A"
typography:
  title:
    fontFamily: Inter
    fontWeight: 700
    fontSize: 1.5rem
    lineHeight: 1.2
  heading:
    fontFamily: Inter
    fontWeight: 600
    fontSize: 1.125rem
  figure:
    fontFamily: Inter
    fontWeight: 700
    fontSize: 1.5rem
    fontFeature: tnum
  body:
    fontFamily: Inter
    fontWeight: 400
    fontSize: 0.875rem
    lineHeight: 1.5
  label:
    fontFamily: Inter
    fontWeight: 600
    fontSize: 0.75rem
  mono:
    fontFamily: ui-monospace, SFMono-Regular, Menlo, Consolas
    fontSize: 0.8125rem
rounded:
  control: 8px
  panel: 11.2px
  card: 20.8px
  badge: 14.4px
  full: 9999px
spacing:
  xs: 4px
  sm: 8px
  md: 12px
  lg: 16px
  xl: 20px
  2xl: 24px
components:
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.on-primary}"
    rounded: "{rounded.badge}"
    height: 44px
  button-outline:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    borderColor: "{colors.rule}"
    rounded: "{rounded.badge}"
    height: 44px
  card:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.card}"
    shadow: "shadow-sm + 1px hairline ring"
  page-header:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.panel}"
  rail:
    backgroundColor: "{colors.rail}"
    textColor: "{colors.rail-text}"
    width: 108px
    rounded: "{rounded.panel}"
  rail-item-active:
    textColor: "{colors.rail-active}"
---

# ID-PRIVACY AI Data Discovery

## Overview

**Source of truth:** the AI Data Discovery design canvas, page **Original Design** (artboards
00a Overview, 01 Choose Data, 02 Configure Detection, 03 Redaction Style, 04 Scan in Progress
and its states, 05 Running Scans, 06 Scan Results, 07 Redaction Preview, New Components, File
Viewer). It is the Data Safeguard design system (vendored in web/src/ds) used as drawn. From the
canvas's **Sentinel Revamp** page the app takes only the five personas (their sidebar order,
home, top-bar action and "Your flow" steps) and the section names. Connectors (00b Sources, 00c
and 00d Add Source) are not restyled: they stay as built.

**Product context:** a local-first tool that finds personal data in documents and connected
systems and writes verified redacted copies. It never shows a raw value: only data types,
counts, masked shapes and masked paths. Zero findings never means safe; regulation mappings are
candidates.

**The one thing to remember:** honest about what it knows. The canvas's numbers are sample data;
the app shows only what it records. A canvas card that needs data the app does not keep (a
0-100 risk score, % protected by technique, regions, business domains, owners per asset,
12-week trends) is left out until the data exists, never filled with made-up numbers.

## Colors

The design system's own tokens (web/src/ds/tokens.css), set in web/src/styles/tokens.css as hex
so web/src/styles/tokens.test.ts holds every text pair to WCAG AA in both themes. Three differ
from the design system by a shade, because its value fails AA for text:

- **primary** #086DE8, not brand-blue-500 #1A77F2 (white on it is 4.23:1). It is the canvas's PI
  category blue.
- dark **text-muted** #8D99B0, not gray-400 (3.50:1 on a dark card).
- dark **destructive** #FC5950, not red-500 (3.71:1 on a dark card).

Use: **primary** for the main action, links and focus; badges as the design system draws them
(the colour on a 10% tint): destructive for High risk and Failed, warning (text in
**warning-ink**, the canvas's override) for Medium, Paused and Pausing, success for Low and
Completed, secondary for Queued and Stopped, info and accent for Running and counts. A system
with no finding has no risk badge: it says "None found". Category colours (PI, PHI, PFI,
Sensitive, Online IDs, Credentials, and custom types) are the canvas's, as fill, tint and ink.

## Typography

Inter (variable, self-hosted from `@fontsource-variable/inter`; the content security policy
allows fonts from the app's own origin only) for everything. Page titles 24/700, card headings
18/600, body 14, labels and secondary lines 12, figures 24/700 with tabular digits. Masked shapes
and paths in the system monospace.

## Layout

- **App shell:** the grey page (**page**) with 16 px padding; the design system's 108 px navy
  rail (logo and ID-PRIVACY®, icon over name for each section, "AI Data Discovery" at the foot)
  on the left; on the right the top bar and the page's cards, 16 px apart.
- **Top bar** (not on the Original Design page; the Sentinel page's top bar in this look): a
  card holding Search (Cmd/Ctrl K), "Viewing as", the persona's action, the theme switch and the
  signed-in person.
- **Page header:** a card (20 px by 24 px padding): breadcrumb or greeting, the 24 px title with
  an optional badge, one line of facts, and the page's main actions on the right.
- **Cards:** white, 20.8 px corners, shadow-sm and a hairline ring, 20 px padding, an 18 px
  heading with a muted line under it.
- **Controls:** 44 px high (buttons, selects, tabs, rail items).
- **Below 768 px** the rail is a drawer behind the top bar's menu button, the top bar wraps and
  scrolls with the page, and nothing scrolls sideways at 375 px.

## Components

The design system's real components (Button, Badge, StatCard, Table, Select, Switch, Tabs,
Dialog, Drawer, EmptyState, Sidebar, UserPill), never look-alikes, plus the canvas's New
Components: Upload Drop Area, File Row with Stage, Scan Progress Card, Scan Control Button
Group, Scan State Badge, Style Picker Card with Live Example, and the Count Tile (detected vs
redacted). Coverage stands next to every count of findings; a coverage texture (web W64) is
always labelled.

### Personas (from the Sentinel page)

A persona orders the rail (its home first, marked "Home"), picks the page "/" opens, offers one
action in the top bar and shows "Your flow" above every page. It hides no section, applies no
filter and grants nothing: what a person may do still comes from their role.

| Persona | Home | Top-bar action | Flow |
|---|---|---|---|
| Chief Privacy Officer / CISO | Overview | Open Reports | Review posture, Drill into top risks, Approve redaction, Export a report |
| DPO / Privacy Analyst | Findings & Review | Review Findings | Triage findings, Check evidence side by side, Approve redaction, Confirm compliance |
| Data Steward / Owner | Data Catalog | New Scan | Pick a system, Choose data to scan, Configure detection, Choose a redaction style, Review redaction |
| Data / Platform Engineer | Sources | Open Sources | Add a source, Choose data, Configure scan, Monitor scan, Check running scans |
| Compliance Auditor | Audit & Compliance | Open Reports | Pick a regulation, Inspect redacted copies, Review findings, Export evidence |

A flow step whose page belongs to one scan links only when the address names a scan.

### Section names

Overview, Detection, Data Catalog (the Inventory), Findings & Review, Sources, Discovery Scans,
Protection Studio (the Redaction page), Policies, Audit & Compliance (Reports), Lookup (admins).

## Do's and Don'ts

- Do use the design system's components and tokens; no raw colour in app.css.
- Do keep every control 44 px high and every text pair AA.
- Do put coverage next to every count of findings, on screen and in exports.
- Do leave out a canvas card the app has no data for; never show sample numbers.
- Don't show a risk badge, a green tick or the word "clean" for zero findings.
- Don't change connectors, their forms or saved sources in a restyle.

## Motion

The design system's: 100 ms hover, 200 ms base, 150 ms drawer for the rail on a phone; nothing
with prefers-reduced-motion.

## Decisions Log
| Date | Decision | Rationale |
|------|----------|-----------|
| 2026-11-29 | Initial design system created (Archivo, Atkinson, Control Room) | /design-consultation; superseded the same day |
| 2026-11-29 | The app follows the canvas's Original Design page, except connectors | The user's request; the canvas is the Data Safeguard design system as drawn (web W68) |
| 2026-11-29 | Five personas, their flows and the section names from the Sentinel page | The user's choices (web W69-W71); replace the four persona homes of web W67 |
| 2026-11-29 | Only real data; canvas cards without data left out | The user's choice; sample numbers would claim what the app does not know |
| 2026-11-29 | primary #086DE8 and two dark shades off the design system | WCAG AA (tokens.test.ts) |
| 2026-11-29 | Nothing folded: Configure's and Redaction Style's Advanced, Overview's More removed | The canvas shows them open; reverses web W53 and W54 (web W72) |
| 2026-11-29 | Completed scans and done files stay neutral (secondary), not success green | Zero findings never reads as safe; the canvas's green is kept for Low risk, uploads and redacted copies |
