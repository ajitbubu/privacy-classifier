# Cleanup and problems

Stop and remove only the containers you started:

```bash
docker stop pii-test-pg && docker rm pii-test-pg
```

| Problem | Do |
|---|---|
| `port is already allocated` | something else uses it: `docker ps --format '{{.Names}} {{.Ports}}'`; pick another free port and adjust the URL; never stop the other container |
| name already in use | a container of that name exists: reuse it (`docker start <name>`) if it is a test container, else choose another name |
| not ready after a minute | `docker logs --tail 50 <name>` |
| Docker not running | ask the user to start Docker Desktop; do not start it yourself |
| disk full | report it; do not prune images or volumes |

At the end, `docker ps -a` shows no test container of yours still running unless the user
wants it kept.
