# Findings

Tables: `assets` (source_id, masked locator, coverage, tier, removed_run_id) and `findings`
(asset_id, structural_path, entity, validation, score, detectors, value_digest, key_id,
first_seen_run_id, last_seen_run_id). `value_digest` is a keyed hash: never select or print it.

- `Store.findings_for_source(source_id)`: the source's findings with their entities.
- Status across runs (`jobs/diff.py`): current, unverified (the object failed or was not read
  this run), not_detected, asset_not_listed. A partial read keeps earlier findings unverified.
- Suppressed findings (`suppressions`, reviewer false-positive marks) are left out of alerts
  and counts; they never lower a tier.
- Unlisted objects: `Store.unlisted_asset_ids(source_id)` (not in the latest listing, or marked
  gone by a change feed).
- Per type: count findings grouped by entity; per object type, join assets.

```sql
SELECT f.entity, COUNT(*) FROM findings f JOIN assets a ON a.id = f.asset_id
WHERE a.source_id = :sid GROUP BY f.entity ORDER BY 2 DESC;
```

Check the real column names in `store.py` before running a query; this file names the idea.
