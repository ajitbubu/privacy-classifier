---
# gstack: design-md-format=spec
name: ID-PRIVACY AI Data Discovery
description: "A quiet survey instrument for personal data: slate and ink, one blue accent, and coverage drawn as texture so nothing unread passes for clean."
colors:
  ground: "#F4F6F9"
  surface: "#FFFFFF"
  text: "#0B1220"
  text-muted: "#4F5B6D"
  rule: "#D9DFE7"
  primary: "#2563EB"
  on-primary: "#FFFFFF"
  primary-tint: "#E5ECF8"
  link: "#1D4ED8"
  risk-high: "#B42318"
  risk-high-tint: "#FDECEA"
  risk-medium: "#B54708"
  risk-medium-tint: "#FEF0E1"
  coverage-ink: "#4F5B6D"
  uncharted: "#AEB7C2"
  done: "#7A8594"
  done-tint: "#EEF1F4"
  ground-dark: "#0E141B"
  surface-dark: "#151D27"
  text-dark: "#DCE3EA"
  text-muted-dark: "#8C98A6"
  rule-dark: "#2A3542"
  primary-dark: "#5B8CFF"
  risk-high-dark: "#F0605A"
  risk-medium-dark: "#F0A04B"
  uncharted-dark: "#4A5666"
typography:
  display:
    fontFamily: Archivo
    fontWeight: 650
    fontSize: 1.5rem
    lineHeight: 2rem
    fontStretch: 112%
    letterSpacing: 0em
  heading:
    fontFamily: Archivo
    fontWeight: 650
    fontSize: 1rem
    lineHeight: 1.5rem
    fontStretch: 112%
  figure:
    fontFamily: Archivo
    fontWeight: 650
    fontSize: 1.5rem
    fontStretch: 112%
    fontFeature: tnum
  body:
    fontFamily: Atkinson Hyperlegible Next
    fontWeight: 400
    fontSize: 0.875rem
    lineHeight: 1.25rem
  table:
    fontFamily: Atkinson Hyperlegible Next
    fontSize: 0.8125rem
    fontFeature: tnum
  label:
    fontFamily: Atkinson Hyperlegible Next
    fontWeight: 600
    fontSize: 0.75rem
    letterSpacing: 0em
  mono:
    fontFamily: JetBrains Mono
    fontSize: 0.78125rem
    letterSpacing: 0.01em
rounded:
  sm: 2px
  md: 4px
  full: 9999px
spacing:
  xs: 4px
  sm: 8px
  md: 12px
  lg: 16px
  xl: 24px
  2xl: 32px
  3xl: 48px
components:
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.on-primary}"
    rounded: "{rounded.md}"
    height: 36px
  button-secondary:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    borderColor: "{colors.rule}"
    rounded: "{rounded.md}"
    height: 36px
  panel:
    backgroundColor: "{colors.surface}"
    borderColor: "{colors.rule}"
    rounded: "{rounded.md}"
  table-row:
    height: 36px
    borderColor: "{colors.rule}"
  badge-risk-high:
    backgroundColor: "{colors.risk-high-tint}"
    textColor: "{colors.risk-high}"
    rounded: "{rounded.sm}"
  badge-risk-medium:
    backgroundColor: "{colors.risk-medium-tint}"
    textColor: "{colors.risk-medium}"
    rounded: "{rounded.sm}"
  badge-done:
    backgroundColor: "{colors.done-tint}"
    textColor: "{colors.text-muted}"
    rounded: "{rounded.sm}"
  badge-verified:
    backgroundColor: "{colors.primary-tint}"
    textColor: "{colors.link}"
    rounded: "{rounded.sm}"
  nav-link-active:
    backgroundColor: "{colors.primary-tint}"
    textColor: "{colors.text}"
    rounded: "{rounded.md}"
---

# ID-PRIVACY AI Data Discovery

## Overview

**Creative North Star:** a survey instrument for personal data. What the scanner read is drawn solid; what it sampled, partly read or could not read is visibly unfinished. Calm, precise, and never claiming more than it read.

**Product context:** a local-first tool that finds personal data in documents and connected systems and writes verified redacted copies. Users are privacy officers (first), security, legal and analysts. It never shows a raw value: only data types, counts, masked shapes and masked paths. Zero findings never means safe; regulation mappings are candidates.

**The one thing to remember:** honest about what it knows.

**Mode per surface:** the whole app is Operate (people finish tasks: review, decide, export). The sign-in page is Operate too. There is no Persuade surface in this app.

**Reference sites:** none (research declined; design knowledge and the approved Control Room look, 2026-11-28).

**Key characteristics:**
- Coverage is texture, and it sits next to every count.
- One accent, used only for actions, focus and verified copies.
- Detection reads as a map of where data lives; redaction reads as a proof sheet.
- Dense tables with tabular figures; panels bordered, never shadowed or nested.
- Grey for completed and zero; green and success colours never mean "no personal data".

## Colors

**Strategy:** Restrained. Cool slate neutrals and ink, one blue accent, two risk hues. Colour is rare so that when it appears it means something.

**Light or dark:** light by default. The use scene is privacy and security staff at office desks in daylight, reading tables for long sessions. The dark theme stays for people who prefer it (the theme switch: light, dark, system); its surfaces step up in lightness from ground to surface to raised, so hierarchy survives without shadows.

- **primary** is for primary actions, the focus ring, links (via **link**) and the "Verified copy" mark. Nothing else is blue: not coverage, not charts, not decoration.
- **risk-high** and **risk-medium** colour only the risk badges and a High-risk figure. A row with no finding has no risk badge: it says "None found" in **text-muted**.
- **coverage-ink** fills and stipples coverage textures; **uncharted** draws the diagonal hatch; **risk-high** draws the cross-hatch of a failed read.
- Dark-theme tints (risk, done, primary) are the dark hue mixed 16% into **surface-dark**; each badge pair is held to AA by web/src/styles/tokens.test.ts like the light ones.
- **done** and **done-tint** mark completed work and zero results. **done** is a fill, strip and icon colour only; badge text on **done-tint** is **text-muted** (#7A8594 on the tint is about 3.3:1, below AA). Success green is reserved for nothing in detection; a redacted, re-scanned copy is "Verified" in the accent, not green.
- Category dots (personal, health, financial, sensitive, online identifiers, credentials, custom) keep their existing hues in web/src/styles/tokens.css (`--cat-*`), shown as small dots and underlines, never as filled blocks.
- Every text pair meets WCAG AA (4.5:1 body, 3:1 large); the existing contrast test in web/src/styles/tokens.test.ts covers the tokens.

## Typography

- **Archivo** (variable, width axis set to about 112, weight 650) for page titles, section headings and headline figures. A wide, sturdy grotesque reads like the title of a map or a survey sheet; sentence case, normal tracking. Never in tables or body text.
- **Atkinson Hyperlegible Next** for body, tables, labels and controls. Its letterforms keep 0 and O, 1, l and I apart, which matters in a product full of IDs, codes and counts read for hours. Tabular figures in tables and counts.
- **JetBrains Mono** only for masked shapes (XXXX@XXXX.XXX), masked paths and identifiers. A masked value should look like a placeholder, never like data.
- Loading: all three are OFL-1.1 and self-hosted through npm: `@fontsource-variable/archivo`, `@fontsource-variable/atkinson-hyperlegible-next` (or `@fontsource/atkinson-hyperlegible-next` 400/600/700), `@fontsource/jetbrains-mono` (already installed). The content security policy allows fonts from the app's own origin only, so no font is ever loaded from a third party. Inter and Source Sans 3 retire when the restyle lands.
- Scale: 24/32 page titles, 16/24 section headings, 24 headline figures, 14/20 body, 13 table, 12 labels and secondary lines, 12.5 mono. Levels differ by size and weight together, never by weight alone.

## Layout

- App frame: a 232 px sidebar (grouped: Overview; Detection: Dashboard, Inventory, Findings, Sources, Scans; Redaction: Dashboard, Jobs, Receipts; Reports; Lookup for admins), a 52 px top bar with breadcrumb, search, theme switch, the "Viewing as" persona switch and the signed-in person.
- Content: max width 1440 px, 20-24 px page padding, 16 px between panels.
- Density: table rows 36 px (44 px where a row carries a sub-line), numbers right-aligned with tabular figures, long text truncated with the full text on hover and focus.
- Breakpoints follow the content area, not only the window: below 1200 px wide content, secondary columns fold into the first column's sub-line; below about 640 px of table width, rows stack into two-line items; below 768 px window width the sidebar becomes the top bar's menu, filters move behind a Filters button and nothing scrolls sideways at 375 px.
- Dashboards: one row of up to four figures, then one full-width summary (a coverage bar on Detection, the job steps on Redaction), then a main table with at most one side panel. No mosaic of tiles.

## Elevation & Depth

Depth comes from borders and surface steps, not shadows. Panels are a 1 px **rule** border on **surface** over **ground**. Popovers and menus use the same border plus one offset shadow (0 4px 12px at 12% ink) so they read as above the page; no zero-offset glows, no frosted glass.

## Shapes

Corners are 4 px on panels, buttons and inputs, 2 px on badges and texture swatches, and fully round only on category chips and the persona avatar. Inside a 4 px panel with 12 px padding, inner elements use 2 px or square corners. Never a card inside a card.

## Components

- **Coverage texture** (the system's one decoration): solid = read in full; stipple = sampled; diagonal hatch = partly read; cross-hatch (risk-high) = failed; outline only = column names only. Drawn as SVG or CSS pattern tiles at 4 px pitch. Used on the 6 px strip at the left of a table row, on the stacked coverage bar, inside coverage badges and on figures that count unread objects. Every texture appears with its text label; never texture alone.
- **Risk badge**: High (risk-high) or Medium (risk-medium) with label text and an icon. Nothing found is the text "None found", never a badge and never "Low". Column names only is an outline badge.
- **Figure**: label above, Archivo number below, tabular. A figure about unread objects carries the partly-read texture on its right edge.
- **Buttons**: primary (accent, white text) for the one main action per screen; secondary (bordered); ghost for Refresh and similar. Hover darkens 6%; focus-visible is a 2 px accent ring with 2 px offset; disabled is 50% opacity with no pointer events.
- **Tables**: header 34 px in label style, body rows 36 px, hover tints the row with **ground**, the first column holds the name and a muted sub-line. Paging shows "Showing 1-200 of N".
- **Persona switch** ("Viewing as"): a select in the top bar. It changes which screen opens first and the default filters; it never changes what a person may do (roles stay viewer, reviewer, admin).
- **Empty, loading and error states** are part of every component: skeleton rows while loading; empty states say what is missing without implying "no personal data"; errors give the fix and a Retry.

### Detection versus redaction

The two jobs are separate workspaces with separate dashboards and different visual grammar.

- **Detection** is a map of where data lives: figures, the coverage bar, worst-risk-first tables with coverage strips, data types with category dots. Its home is the Detection dashboard; the Inventory, Findings, Sources and Scans sit under it.
- **Redaction** is a proof sheet: ink and grey only, the detected and redacted versions in two strict columns, the job's steps (Detection done, Style chosen, Preview and approve, Write copies, Verify by re-scan) across the top. Blue appears in redaction only on a copy whose re-scan verified it ("Verified copy" with a small triangle mark). Its home is the Redaction dashboard (the Redaction page), which lists the jobs; receipts stay per file in Scan Results and are linked from it.

### Persona homes

A persona picks the page "/" opens and nothing else: no filter is applied, no section hidden,
no permission changed.

| Persona | Opens on | What that page leads with |
|---|---|---|
| Privacy officer | Inventory | every system, owner, coverage, candidate regulations |
| Security | Detection dashboard | worst risk first, coverage of every system |
| Legal | Redaction dashboard | verified copies, receipts linked per file |
| Analyst | Findings | Needs action |

## Do's and Don'ts

- Do put coverage next to every count of findings, on screen and in exports.
- Do keep the accent for actions, focus and verified copies only.
- Do label every texture, badge and colour with text.
- Do keep detection and redaction on separate screens with separate dashboards.
- Do use tabular figures for every number in a table or figure.
- Don't show a risk badge, a green tick or the word "clean" for zero findings.
- Don't use Inter, Roboto or a system font as the display voice; Archivo carries headings.
- Don't build dashboards from a mosaic of same-sized tiles or nest a panel inside a panel.
- Don't colour coverage blue or put blue on a redaction screen before verification.
- Don't add gradients, glows, illustrations or decorative icons in coloured circles.

## Motion

- **Approach:** minimal-functional.
- **Easing:** enter ease-out, exit ease-out, move ease-in-out.
- **Duration:** micro 80 ms (hover), short 150 ms (menus, toggles), medium 180 ms (panels opening); nothing longer.
- **Reduced motion:** with prefers-reduced-motion, no transitions at all.
- **The one authored moment:** when a redacted copy's re-scan finishes, its row's status changes to "Verified copy" with a single 180 ms fade of the triangle mark. Nothing else animates on its own.

## Decisions Log
| Date | Decision | Rationale |
|------|----------|-----------|
| 2026-11-29 | Initial design system created | /design-consultation on the approved Control Room look (2026-11-28) and the memorable thing "honest about what it knows"; combined with an independent in-session designer's "Survey Sheet" direction (coverage textures, map versus proof sheet, Atkinson Hyperlegible Next); preview approved as an HTML page because the image service was rate-limited |
| 2026-11-29 | Coverage drawn in ink, never the accent | The preview showed blue coverage breaking "blue means action, focus, verified only" |
| 2026-11-29 | Done badge text is text-muted, not done | Eng review D7: #7A8594 on #EEF1F4 fails WCAG AA (tokens.test.ts); text-muted gives about 6.1:1 |
| 2026-11-29 | No separate Jobs or Receipts pages | Eng review D2: jobs stay on the Redaction page, receipts per file in Scan Results |
| 2026-11-29 | A persona sets the home page only | Eng review outside voice: a default filter on Security's home would hide fully read high-risk systems |
