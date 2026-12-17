# Country identifier packs

One YAML file per country or format family (gap T85 slice; the regulatory coverage plan's idea
B, docs/plans/2026-11-30-regulatory-coverage-plan.md). `identifiers.load_packs()` reads them in
`identifiers.PACK_ORDER` at import; a pack that cannot load fails with its file name, never as
zero rules.

```yaml
description: 'Canada'
rules:
  - entity: CA_SIN                       # a policy entity (policy/policy.py ENTITY_TRAITS)
    pattern: '(?<![\w.-])\d{3}[ -]?\d{3}[ -]?\d{3}(?![\w-])'
    labels: ['\bSIN\b|social insurance']  # regexes, joined with |; English and Latin-script
    script_labels:                        # optional; phrases in a script of SCRIPT_EDGES
      devanagari: ['आधार']                # Devanagari: no letter or sign on either side
                                          # thai: no edge check (Thai has no spaces)
    check: ca_sin                         # a name in identifiers.CHECKS
    has_checksum: true                    # default true; false: structure and label only
    standalone: false                     # default false; true: reported without a label
```

How a match is judged (identifiers.py docstring): valid and (labelled or standalone) is a
candidate; invalid but labelled goes to review; otherwise it is dropped. Mark a rule
`standalone` only when a random value passes its format and check less than about 1 time in
1,000 (spec section 3, assumption A2). One exception (gap T148, the user's decision): UPI IDs
whose handle is on in.yaml's list of known UPI handles; with no checksum, such a match without a
label is `standalone_structure_only`, not evidence. A value two rules of one entity match is
reported once, by the first.

To add a country: a new file here, its name in `PACK_ORDER`, any new check in `CHECKS`, gold in
`eval/build_corpus.py` `ID_RULE_GOLD`, unit tests, a policy entity if it is new, and the
coverage row in data/regulatory/coverage.yaml. The packs are fingerprinted by the release gate.
