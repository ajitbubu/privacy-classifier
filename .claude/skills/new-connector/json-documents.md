# JSON documents

Copy the shape of `connectors/mongodb.py`, `firebase.py` or `slack.py`.

- One asset per collection (or per channel per month for chat): each document becomes one JSON
  line read through the JSONL extraction, so field paths become segments
  (`customers/*/email`). Never use a document id as a locator part that could name a person.
- Leave out binary values and references; never keep password hashes or salts (firebase).
- Modes: `sampled` (the store's random sample), `full` (past `MAX_BYTES` read in key ranges and
  committed per part, as `CollectionParts`, gap T115; mixed key types refused),
  `metadata_only` (field paths only).
- Closed periods (a past month of chat) can be skipped after one read; the open one every run.
- System collections, views and internal databases are not listed.
- The connection URL comes from a secret file; never printed, never in an error.
