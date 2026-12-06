# After the rebuild

- `docker compose -f deploy/compose.yaml ps`: api and worker up (healthy); migrate exited 0.
- `https://localhost:8443` loads; the page the user asked about shows the change (the
  `drive-local-app` skill).
- No scan started: no run began at the restart; saved sources have no due run unless the user
  scheduled one.
- Report: the commit now running, the store revision, the extras and adapter in the image, and
  anything not checked. Note it where the team keeps the app's state.
