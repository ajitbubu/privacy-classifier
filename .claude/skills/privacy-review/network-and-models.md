# Network and models

- [ ] No new hosted inference or external call without the user's explicit approval.
- [ ] Model selection only in `providers.py` / `settings.py`; assets load with
      `local_files_only=True`; nothing downloads at scan time.
- [ ] HTTPS only (`check_endpoint`); redirects never followed with credentials; a token sent
      only to its own host; next links followed only under the configured API root.
- [ ] Ids from a provider checked against a pattern before they enter a URL or query.
- [ ] XML parsed with defusedxml, no DTD.
- [ ] TLS certificates checked by default for databases and servers; host keys pinned for SFTP,
      never trusted on first use.
- [ ] Saved sources: credentials write-only, decrypted only into memory; a change of where they
      go asks for them again; hosts within `PII_SOURCE_HOSTS`.
- [ ] OAuth: state single-use, one person's, short-lived; refresh tokens never sent to the
      browser.
