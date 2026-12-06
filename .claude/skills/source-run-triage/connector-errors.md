# The run failed: the source could not be listed

A run fails as a whole when the listing (or sign-in) fails. Nothing read earlier is lost:
earlier findings stay, unverified, and nothing is marked gone.

1. Take the code from `runs.error_code` (or the run's summary `error`).
2. Find it in the connector's runbook, `docs/runbooks/<kind>.md`, "Errors" table. Codes not
   there are in `docs/runbooks/source-failure.md` ("`failed`: the source could not be listed":
   filesystem, SQL, S3, SFTP, SharePoint, OneDrive, mail).
3. Find where it is raised: `grep -rn '"<code>"' src/pii_app/connectors src/pii_app/jobs`.
   Read the branch: which HTTP status or exception maps to it.
4. Common causes by suffix:

| Suffix | Usual cause |
|---|---|
| `_auth_failed` | secret expired or rotated, wrong tenant/client, clock skew for signed JWTs |
| `_access_denied` | scope or permission not granted, admin consent missing, access policy |
| `_unreachable` | proxy, firewall, DNS, egress allowlist (`PII_SOURCE_HOSTS` for saved sources) |
| `_missing` (folder, site, mailbox, bucket) | wrong id or path, or not shared with the account |
| `_secret_unreadable`, `_credentials_invalid` | secret file not mounted, wrong owner, wrong format |
| `_endpoint_not_https` | a non-default URL in the job; leave the provider's default |
| `_driver_missing` | the image lacks the extra (see the `docker-rebuild` skill, `PII_EXTRAS`) |

5. Look at the source's settings (job file, or the saved source's form fields), never its
   secrets. A saved source's credentials are write-only; the user re-enters them.
