# 5. Commit and push

- `git status --short` first: another session may have edits in the same tree. Stage only this
  slice's files by explicit path (`git add path/a path/b`); never `git add -A` or `.` (a project
  hook refuses them). Files under `.claude/` need `git add -f` (they are excluded locally).
- Never stage secrets, `.env`, model files, scan results or screenshots.
- Message: one paragraph saying what changed for the user and why, the user's decisions it
  follows, the tests added, the measured suite counts, and the spec item in parentheses at the
  end; then the attribution trailer the session asks for.
- `git push` to the open PR's branch. Never merge, never force-push without the user.
- Check `git log -1` shows your commit at HEAD (a concurrent session can commit in between).
