# Contributions to the Data Safeguard UCM design system

From the AI Data Discovery web app (`web/` in the privacy-classifier repository), built on
the vendored design system bundle: namespace `DataSafeguardPMPDesignSystem_85ce82`, canvas
version 1794660661-621a, design system artifact version 1794631298-f6c4.

This lists what the app had to add on top of the design system, so it can be taken into
the design system itself, and two defects found in the bundle. Nothing here has been
applied to the design system yet. File paths are in the privacy-classifier repository.

## Summary

| # | Item | Kind | Source |
|---|---|---|---|
| 1 | Data-category colours, with a text-safe shade each | Tokens | `web/src/styles/app.css` |
| 2 | Redaction-outcome fills | Tokens | `web/src/styles/app.css` |
| 3 | Status badge: one map from state to variant, icon and label | Component | `web/src/status/badges.tsx` |
| 4 | Accessible dialog: focus moves in, stays in, and returns | Component | `web/src/components/AccessibleDialog.tsx` |
| 5 | Step indicator | Component | `web/src/components/Steps.tsx` |
| 6 | Outcome bar | Component | `web/src/pages/ScanResults.tsx` (`OutcomeBar`) |
| D1 | `Select` label is not announced | Defect | workaround in `web/src/ds/index.ts` |
| D2 | The bundle mounts its demo portal onto `#root` | Defect | workaround in `web/src/ds/setup.ts` |

## 1. Data-category colours

Seven categories of personal data, each with a fill for swatches and bars, and an "ink" shade
for text and icons on white. Contrast against white (`#ffffff`), computed with the WCAG 2
formula:

| Category | Fill token | Fill | Contrast | Ink token | Ink | Contrast |
|---|---|---|---|---|---|---|
| Personal information | `--cat-pi` | `#2563eb` | 5.17 | `--cat-pi-ink` | `#1d4ed8` | 6.70 |
| Health information | `--cat-phi` | `#14a38b` | 3.16 | `--cat-phi-ink` | `#0b6b5b` | 6.43 |
| Financial information | `--cat-pfi` | `#f2a23a` | 2.10 | `--cat-pfi-ink` | `#8a5300` | 6.33 |
| Sensitive categories | `--cat-sens` | `#5b21b6` | 8.98 | `--cat-sens-ink` | `#5b21b6` | 8.98 |
| Online identifiers | `--cat-oid` | `#c3cedd` | 1.59 | `--cat-oid-ink` | `#475569` | 7.58 |
| Credentials | `--cat-cred` | `#1b2b4b` | 14.06 | `--cat-cred-ink` | `#1b2b4b` | 14.06 |
| Custom (types people add) | `--cat-custom` | `#9d174d` | 7.88 | `--cat-custom-ink` | `#9d174d` | 7.88 |

Every ink shade passes 4.5:1 for text. Three fills do not: health (3.16) passes 3:1 for
graphics only, and financial (2.10) and online identifiers (1.59) are below 3:1. Fills are
therefore only used as swatches beside a text label, never as the only signal and never as
text. The design system should carry the same rule.

## 2. Redaction-outcome fills

Three outcomes that must be told apart without relying on colour, so each has its own
pattern:

| Token | Value | Meaning |
|---|---|---|
| `--res-redacted` | `var(--success)`, solid | Redacted and verified |
| `--res-awaiting` | diagonal hatch of `var(--warning)` | Awaiting review |
| `--res-not` | `var(--gray-400)`, with `--res-not-border: 1px dashed var(--gray-700)` in legends | Not redacted |

## 3. Status badge

`StatusBadge` wraps the design system's `Badge` with a Lucide icon and a label, driven by
one table per kind of state (`SCAN_STATES`, `COVERAGE`, `OUTCOME`, `CAPABILITY`, `DOWNLOAD`).
Screens never choose a badge colour themselves.

Two rules in those tables are deliberate and worth keeping if this becomes a design-system
component:

- The icon is decorative (`aria-hidden`); the label is always present as text.
- "Completed" and "Scanned" use the neutral `secondary` variant, not `success`. A finished
  scan says nothing about the data being safe, least of all when it found nothing. Only a
  verified redaction (`OUTCOME.verified`) and a ready download are `success`.

## 4. Accessible dialog

The design system's `Dialog` is visual only. `AccessibleDialog` adds:

- focus moves into the dialog when it opens, to the element marked `data-autofocus` (the
  safest action, for example "Keep Files" in a delete confirmation), else the first
  focusable element;
- Tab and Shift+Tab stay inside the dialog;
- Escape closes it;
- focus returns to whatever opened it;
- `aria-labelledby` and `aria-describedby` point at its title and description.

These belong in `Dialog` itself.

## 5. Step indicator

`Steps` shows a numbered sequence with done, current and to-do states. It is a `nav` with
an ordered list; the current step has `aria-current="step"`, and a finished step adds the
words "(done)" for screen readers, so state is not carried by colour alone. Styles:
`.steps`, `.step`, `.step-dot`, `.step-line` in `web/src/styles/app.css`. The four step
names are fixed in the component today; a design-system version would take them as a prop.

## 6. Outcome bar

`OutcomeBar` is a single bar split into redacted, not redacted and awaiting, using the
fills from section 2. It has `role="img"` and an `aria-label` that states all four numbers
("Email address: 2 detected, 2 redacted, 0 not redacted, 0 awaiting review"), so the bar
never has to be read visually. Styles: `.obar`, `.obar-red`, `.obar-not`, `.obar-await`,
and `.legend` for the key.

## Defects in the bundle

### D1. `Select` label is not announced

`Select` puts `aria-label` / `aria-labelledby` on a wrapper `div` that has no role. A
screen reader therefore announces the trigger button by its current value only: "GDPR,
button", not "Starting point, GDPR, button".

Workaround in the app: `web/src/ds/index.ts` passes `role="group"` to the wrapper, so the
label is announced when focus enters it.

Suggested fix: put the label on the trigger button (or give the wrapper a role and connect
the trigger to it).

### D2. The bundle mounts its demo portal onto `#root`

`bundle.js` ends with the design system's demo app (`ui_kits/pmp-portal/App.jsx`). When the
bundle loads and a global `ReactDOM` exists, the demo calls `ReactDOM.createRoot` on
`#root`, which is the host application's own root element.

Workaround in the app: `web/src/ds/setup.ts` sets the global `React` the bundle needs and
deletes any global `ReactDOM`, so the demo fails inside the bundle's own try/catch and
mounts nothing. `web/src/ds/ds.test.ts` checks that this is the only load error.

Suggested fix: do not ship the demo kit in the distributable bundle.

## Also changed in the vendored copy

`bundle.css` is unchanged except that its two Google Fonts `@import` lines are removed. The
app is a local-first privacy tool, so fonts are self-hosted from npm
(`@fontsource-variable/inter`, `@fontsource/source-sans-3`) and no page load contacts a third
party. A design-system build without remote font imports would remove the need for this edit.
