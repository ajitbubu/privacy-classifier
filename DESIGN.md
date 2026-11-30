---
# gstack: design-md-format=spec
name: Sentinel (ID-PRIVACY AI Data Discovery)
description: "The canvas's Sentinel Revamp look: a full-width top bar, a white 232 px sidebar, white 8 px cards with a hairline and a soft shadow on a cool grey page, Inter, one indigo for actions, category chips told apart by shape as well as colour, and coverage beside every count."
source: "AI Data Discovery canvas (claude.ai artifact 1kckusjZYSFaDbV8yTHiT7), page Sentinel Revamp: S1-S5 persona landings, F1-F6 flow screens, SxTopbar, SxSidebar, SxFlow, SxNba. Connectors (S4 Data Sources, the Add Source drawer, Choose Data's source mode) stay as built. Handoff spec: the Sentinel Handoff artifact (web W73-W80)."
colors:
  page: "#F4F5F8"
  surface: "#FFFFFF"
  surface-2: "#F8F9FB"
  text: "#151826"
  text-2: "#4A5063"
  text-faint: "#62687A"
  rule: "#E3E5EC"
  rule-2: "#EEF0F4"
  primary: "#3B3FD8"
  on-primary: "#FFFFFF"
  accent: "#ECECFC"
  accent-ink: "#2A2DB0"
  destructive: "#C62828"
  risk-high: "#B84A0A"
  warning: "#8A5E00"
  success: "#2B7549"
  page-dark: "#0F1117"
  surface-dark: "#171A23"
  surface-2-dark: "#1D212C"
  text-dark: "#E8EAF2"
  text-2-dark: "#B4B9C9"
  text-faint-dark: "#9399AC"
  rule-dark: "#2A2F3D"
  primary-dark: "#7C80FF"
  accent-dark: "#23254A"
  accent-ink-dark: "#A9ACFF"
  destructive-dark: "#FF7A7A"
  warning-dark: "#E5B53A"
  success-dark: "#5FC48C"
typography:
  title:
    fontFamily: Inter
    fontWeight: 700
    fontSize: 1.5rem
    lineHeight: 1.2
  heading:
    fontFamily: Inter
    fontWeight: 600
    fontSize: 0.9375rem
  figure:
    fontFamily: Inter
    fontWeight: 700
    fontSize: 1.75rem
    lineHeight: 1.15
    fontFeature: tnum
  body:
    fontFamily: Inter
    fontWeight: 400
    fontSize: 0.875rem
    lineHeight: 1.5
  sub:
    fontFamily: Inter
    fontWeight: 400
    fontSize: 0.78125rem
  label:
    fontFamily: Inter
    fontWeight: 600
    fontSize: 0.75rem
    textTransform: uppercase
    letterSpacing: 0.04em
  mono:
    fontFamily: ui-monospace, SFMono-Regular, Menlo, Consolas
    fontSize: 0.78125rem
rounded:
  control: 8px
  card: 8px
  segment: 6px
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
    rounded: "{rounded.control}"
    height: 44px
  button-outline:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    borderColor: "{colors.rule}"
    rounded: "{rounded.control}"
    height: 44px
  card:
    backgroundColor: "{colors.surface}"
    borderColor: "{colors.rule}"
    rounded: "{rounded.card}"
    shadow: "0 1px 2px rgba(20,24,40,.06), 0 1px 3px rgba(20,24,40,.05)"
    padding: 16px
  topbar:
    backgroundColor: "{colors.surface}"
    borderColor: "{colors.rule}"
    height: 64px
  sidebar:
    backgroundColor: "{colors.surface}"
    width: 232px
  sidebar-item-active:
    backgroundColor: "{colors.accent}"
    textColor: "{colors.accent-ink}"
---

# Sentinel (ID-PRIVACY AI Data Discovery)

## Overview

**Source of truth:** the AI Data Discovery design canvas, page **Sentinel Revamp**. Its five
persona landings (S1 Overview for the CPO, S2 Findings & Review for the DPO, S3 Data Catalog for
the Steward, S4 Data Sources for the Engineer, S5 Audit & Compliance for the Auditor), its flow
screens (F1 Choose What to Scan, F2 Configure Detection, F3 Protection Studio, F4 Scan in
Progress and its states, F5 Discovery Scans, F6 Redaction Preview) and its shared parts (top bar,
sidebar, "Your flow", Next Best Action). Connectors are not restyled beyond the shared tokens:
S4, the Add Source drawer and Choose Data's source mode stay as built. The per-screen handoff
(what was built, what maps where, every gap) is the Sentinel Handoff artifact.

**Product context:** a local-first tool that finds personal data in documents and connected
systems and writes verified redacted copies. It never shows a raw value: only data types,
counts, masked shapes and masked paths. Zero findings never means safe; regulation mappings are
candidates without legal review.

**The one thing to remember:** honest about what it knows. The canvas's numbers are sample data;
the app shows only what it records. A canvas element that needs data the app does not keep (a
risk score or "critical" level, a control matrix, re-identification risk, utility scores, an
SLA, lineage, a live findings feed, detector switches, a confidence slider) is left out until the
data exists, never filled with made-up numbers. Features the app has and the canvas omits
(filters, bulk actions, retry, activity timelines, the refused-file lists) stay.

## Colors

Sentinel's tokens, set in web/src/styles/tokens.css as hex so web/src/styles/tokens.test.ts
holds every text pair to WCAG AA in both themes. One differs from the canvas: **success / low**
is #2B7549, not #2E7D4F (4.45:1 on its tint fails AA for small text).

Use: **primary** (indigo) for the main action, links, focus and the running bar; **accent** with
**accent-ink** for the current sidebar item, pressed segments and the Running pill. Risk is
High (risk-high on its tint), Medium (warning) and Low (success): the app has no score and no
"critical" level. **destructive** is for Failed and errors only. Completed, Done and Stopped are
neutral (text-2 on surface-2), never green: a stop is a choice and zero found is not safe.
Category colours (PI blue, PHI teal, PFI orange, Sensitive violet, Online IDs, Credentials,
custom) are the canvas's families, drawn as chips: ink on a 15% tint, with a marker shape.

## Typography

Inter (variable, self-hosted from `@fontsource-variable/inter`; the content security policy
allows fonts from the app's own origin only). Page titles 24/700; card headings 15/600; body 14;
secondary lines 12.5 in text-faint; column and KPI labels 12/600 uppercase, 0.04em; figures
28/700 with tabular digits. Masked shapes and paths in the system monospace at 12.5.

## Layout

- **App shell:** the top bar full width and sticky (64 px: the Sentinel mark and name, Search
  with Cmd/Ctrl K, "Viewing as", the persona's action, the theme switch, the signed-in person);
  below it the white 232 px sidebar (sticky under the top bar) and the page on the grey page
  colour with 20 px by 24 px padding, cards 16 px apart.
- **Sidebar:** the persona's label ("All sections" without one), one link per section with its
  icon, the persona's home marked "Home", the active scan count on Discovery Scans, New Scan for
  reviewers, and the footer line "Evidence is always masked. Values are never shown by default."
- **Page header:** not a card: breadcrumb ("Sentinel › Section"), the 24 px title with an
  optional badge, one line of facts, the page's actions on the right.
- **Above the page:** "Your flow" (the persona's steps) on every page, and Next Best Action on
  the persona's home only, taken from what is really waiting.
- **Cards:** white, 8 px corners, 1 px rule, the soft shadow, 16 px padding, a 15 px heading.
  KPI cards: label, figure, one muted line; no icons.
- **Controls:** 44 px high (buttons, selects, segments, sidebar items).
- **Below 768 px** the sidebar is a drawer behind the top bar's menu button, the top bar takes
  two rows, and nothing scrolls sideways from 390 px to 1920 px.

## Components

The design system's real components (Button, Badge, StatCard, Table, Select, Switch, Tabs,
Dialog, Drawer, EmptyState, UserPill), restyled by tokens, plus the app's own: category chips
with marker shapes (square, circle, diamond, triangle), the segmented view switch (Findings'
Review Queue, Breakdown and Redaction Log), split list-and-detail (Data Catalog), the Count Tile
(detected vs redacted), Scan State Badge, the stop and pause dialogs. Coverage stands next to
every count of findings; a coverage texture is always labelled.

### Personas

A persona orders the sidebar (its home first, marked "Home"), picks the page "/" opens, offers
one action in the top bar, shows "Your flow" above every page and Next Best Action on its home.
It hides no section, applies no filter and grants nothing: what a person may do still comes from
their role.

| Persona | Home | Top-bar action | Flow |
|---|---|---|---|
| Chief Privacy Officer / CISO | Overview | Open Reports | Review posture, Drill into top risks, Approve redaction, Export a report |
| DPO / Privacy Analyst | Findings & Review | Review Findings | Triage findings, Check evidence side by side, Approve redaction, Confirm compliance |
| Data Steward / Owner | Data Catalog | New Scan | Pick a system, Choose data to scan, Configure detection, Choose a redaction style, Review redaction |
| Data / Platform Engineer | Sources | Open Sources | Add a source, Choose data, Configure scan, Monitor scan, Check running scans |
| Compliance Auditor | Audit & Compliance | Open Reports | Pick a regulation, Inspect redacted copies, Review findings, Export evidence |

### Section names

Overview, Detection, Data Catalog (the Inventory), Findings & Review, Sources, Discovery Scans,
Protection Studio (the Redaction page), Policies, Audit & Compliance (Reports), Lookup (admins).

## Do's and Don'ts

- Do use the tokens; no raw colour in app.css (tokens.test.ts fails on it).
- Do keep every control 44 px high and every text pair AA.
- Do put coverage next to every count of findings, on screen and in exports.
- Do keep upload items and source values apart; never add them up.
- Do leave out a canvas element the app has no data for; never show sample numbers.
- Don't show a risk badge, a green tick or the word "clean" for zero findings.
- Don't claim legal applicability, readiness or anonymity; packs and mappings are candidates.
- Don't change connectors, their forms or saved sources in a restyle.

## Motion

100 ms hover, 200 ms base, 150 ms drawer for the sidebar on a phone; progress bars change width
without animation on poll; nothing moves with prefers-reduced-motion.

## Decisions Log
| Date | Decision | Rationale |
|------|----------|-----------|
| 2026-11-29 | Initial design system created (Archivo, Atkinson, Control Room) | /design-consultation; superseded the same day |
| 2026-11-29 | The app follows the canvas's Original Design page, except connectors | The user's request (web W68); superseded the same day by Sentinel |
| 2026-11-29 | Five personas, their flows and the section names from the Sentinel page | The user's choices (web W69-W71) |
| 2026-11-29 | Only real data; canvas cards without data left out | The user's choice; sample numbers would claim what the app does not know |
| 2026-11-29 | Completed scans and done files stay neutral, not success green | Zero findings never reads as safe |
| 2026-11-29 | The look moves to the Sentinel Revamp page: top bar, white sidebar, 8 px cards, indigo | The user's choice at handoff ("Sentinel, its look too"); web W73 |
| 2026-11-29 | success / low #2B7549, a shade off the canvas | WCAG AA on its tint (tokens.test.ts) |
| 2026-11-29 | Risk stays High / Medium / Low; no score, no Critical | The app computes no score; a level it cannot back would mislead |
| 2026-11-29 | Seven categories as Sentinel chips; no "PII" family | The catalog has pi, phi, pfi, sens, oid, cred, custom; names and IDs are in pi |
| 2026-11-29 | Detection and redaction stay two flows; F2 ends in Start Detection | The canvas's six-step wizard picks a style before the scan; the app's split is a built requirement (web W32) |
| 2026-11-29 | Stopped stays neutral, not the canvas's red | A stop is a person's choice; red beside partial results reads as broken data |
| 2026-11-29 | Left out: risk scores, control matrix, readiness, re-identification risk, utility, multi-person approval, live findings feed, detector switches, confidence slider, SLA, lineage | No data or contrary to product rules; listed in the handoff |
