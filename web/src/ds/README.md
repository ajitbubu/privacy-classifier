# Data Safeguard UCM design system (vendored)

Copied from the design canvas (namespace `DataSafeguardPMPDesignSystem_85ce82`,
canvas version 1794660661-621a; design system artifact version 1794631298-f6c4).

- `tokens.css`, `bundle.js`: unchanged copies.
- `bundle.css`: unchanged except the two Google Fonts `@import` lines are removed.
  This is a local-first privacy tool; fonts are self-hosted from npm
  (`@fontsource-variable/inter`, `@fontsource/source-sans-3`) so no page load
  contacts a third party.

`bundle.js` reads a global `React`; `index.ts` sets it before loading the bundle.
Update by re-copying from the canvas; do not edit these files by hand.

**Demo portal:** `bundle.js` ends with the design system's demo app
(`ui_kits/pmp-portal`), which mounts itself onto `#root` if a global `ReactDOM`
exists. `setup.ts` keeps `ReactDOM` off the global object, so the demo fails
inside the bundle's try/catch; `ds.test.ts` checks this.
