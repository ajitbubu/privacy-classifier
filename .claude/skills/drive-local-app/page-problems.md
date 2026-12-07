# A page looks wrong or a change is missing

1. Is the change in what runs? Docker: the image may predate the merge; compare the build time
   with the commit (`git log -1 --format=%ci <commit>`). The fix is a rebuild, which is the
   user's call (the `docker-rebuild` skill).
2. Dev stack: Vite serves the checkout; hard-reload. The API needs a restart for Python changes.
3. Console and network: errors in the browser console; a 4xx/5xx from `/api` (the body has a
   code, never values).
4. Store schema: a page failing after a pull often means `privacy-scan migrate` was not run.
5. Data: an empty page may be correct (no runs yet); check the store (the `store-queries` skill)
   before calling it a bug.
6. Design: compare with `DESIGN.md` and the design canvas; flag differences, do not restyle
   without asking.
