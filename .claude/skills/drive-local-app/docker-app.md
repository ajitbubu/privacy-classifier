# The Docker app

- Compose project `privacy-classifier` (`deploy/compose.yaml`, started by
  `deploy/local-up.sh`): migrate, api (https on 127.0.0.1:8443), worker. The user's app: look,
  do not change.
- What runs: `docker compose -f deploy/compose.yaml ps`; the image's build time against the
  commit you expect.
- The certificate is self-signed: accept it in the automated browser only.
- Sign-in uses the user's own key: ask the user to sign in, or use a session they already have.
  The `/api` routes refuse a bare `X-API-Key` from curl (the browser checks).
- The worker runs saved sources when due. Do not press Scan Now or Resume on a source, and do
  not change schedules.
