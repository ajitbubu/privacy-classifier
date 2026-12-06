# Building a commit that is not checked out

The editor checkout may be on another branch with someone's work in progress: never switch it.

1. A temporary worktree of the target, outside the repo:
   `git worktree add <scratch dir>/build-<sha> <sha>`.
2. Build from there with `PII_SECRETS_DIR` pointing at the main checkout's `deploy/secrets`
   (the worktree has none, and must not get copies).
3. The compose file of the target commit is the one to use (older branches had a scanner-only
   compose file).
4. Remove the worktree afterwards: `git worktree remove <scratch dir>/build-<sha>`.

Then continue with [rebuild.md](rebuild.md) steps 3-4 and [verify.md](verify.md).
