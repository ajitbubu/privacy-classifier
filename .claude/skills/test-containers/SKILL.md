---
name: test-containers
description: Start, check and stop the disposable database containers privacy-classifier's integration tests use (PostgreSQL for ledger and store tests, MySQL, MariaDB, MongoDB), by name, without touching any other container, volume or the app's store. Use before running database-backed tests and to clean up after them.
---

# Disposable test containers

Category: Infrastructure Ops. Safety-gated: only containers this skill names, started by you.

## Safety gates

- Before starting, list what exists: `docker ps -a --format '{{.Names}}\t{{.Status}}'`. Reuse
  a container of the same name; never remove one you did not start in this session.
- Never touch the app's containers (`privacy-classifier-*`), their volumes, or any `--volumes`
  prune. No `docker system prune`, no `docker rm -f $(...)`.
- Throwaway passwords only (`pw`); ports bound to 127.0.0.1.
- Stop what you started when the database tests are done.

## Containers

| Name | Start | Test env |
|---|---|---|
| `pii-test-pg` | `docker run -d --name pii-test-pg -e POSTGRES_PASSWORD=pw -e POSTGRES_DB=piitest -p 127.0.0.1:54329:5432 postgres:16` | `PII_TEST_POSTGRES_URL=postgresql+psycopg://postgres:pw@127.0.0.1:54329/piitest` |
| `pii-test-mysql` | `docker run -d --name pii-test-mysql -e MYSQL_ROOT_PASSWORD=pw -e MYSQL_DATABASE=piitest -p 127.0.0.1:33061:3306 mysql:8.4` | `PII_TEST_MYSQL_URL=mysql+pymysql://root:pw@127.0.0.1:33061/piitest` |
| `pii-test-mariadb` | `docker run -d --name pii-test-mariadb -e MARIADB_ROOT_PASSWORD=pw -e MARIADB_DATABASE=piitest -p 127.0.0.1:33062:3306 mariadb:11` | `PII_TEST_MARIADB_URL=mariadb+pymysql://root:pw@127.0.0.1:33062/piitest` |
| `pii-test-mongo` | `docker run -d --name pii-test-mongo -e MONGO_INITDB_ROOT_USERNAME=root -e MONGO_INITDB_ROOT_PASSWORD=pw -p 127.0.0.1:27018:27017 mongo:7` | `PII_TEST_MONGODB_URL=mongodb://root:pw@127.0.0.1:27018/?authSource=admin` |

Oracle, SQL Server and SAP HANA have their own Compose profiles and runbooks
(`deploy/compose.yaml` profiles `test-db`, `test-oracle`; `docs/runbooks/sap-hana.md`).

## Ready checks

- PostgreSQL: `docker exec pii-test-pg pg_isready -U postgres`
- MySQL / MariaDB: `docker exec pii-test-mysql mysqladmin ping -ppw` (it takes about 20 s)
- MongoDB: `docker exec pii-test-mongo mongosh -u root -p pw --quiet --eval 'db.runCommand({ping:1})'`

## Run and clean up

```bash
PII_TEST_POSTGRES_URL=... pytest tests/integration/test_ledger_runs.py -q
docker stop pii-test-pg && docker rm pii-test-pg      # only the ones you started
```
