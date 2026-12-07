# Numbering

- Next number: `ls src/pii_app/store/migrations/versions/` and take the next four digits.
- Check `origin/main` and open PRs as well (`git fetch`, `git ls-tree origin/main
  src/pii_app/store/migrations/versions/`): two branches adding the same number collide.
- `revision = "00NN"`, `down_revision = "00MM"` (the newest one on your base).
- A collision after a merge: renumber yours to follow main's newest and fix `down_revision`;
  never leave two heads. Stacked PRs inherit the chain of their base; when a base branch is
  deleted, the stacked PR closes and must be reopened against main.
