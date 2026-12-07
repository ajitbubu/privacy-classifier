---
name: test-containers
description: Start, check and stop the disposable database containers privacy-classifier's integration tests use (PostgreSQL for ledger and store tests, MySQL, MariaDB, MongoDB), by name, without touching any other container, volume or the app's store. Use before running database-backed tests and to clean up after them.
---

# Disposable test containers

Category: Infrastructure Ops. Safety gates, always:

- List first: `docker ps -a --format '{{.Names}}\t{{.Status}}'`. Reuse a container of the same
  name; never remove one you did not start in this session.
- Never touch the app's containers (`privacy-classifier-*`) or any volume; no `prune`, no
  `docker rm -f $(...)`.
- Throwaway password `pw`, ports on 127.0.0.1 only. Stop what you started when done.

Match the tests you are running and read the linked file:

| Tests | Read |
|---|---|
| Ledger, store on PostgreSQL, credentials, budgets (`PII_TEST_POSTGRES_URL`) | [postgres.md](postgres.md) |
| SQL connector and transforms on MySQL or MariaDB | [mysql-mariadb.md](mysql-mariadb.md) |
| MongoDB connector | [mongodb.md](mongodb.md) |
| Oracle, SQL Server, SAP HANA | [other-databases.md](other-databases.md) |
| A container will not start, a port is taken, cleanup | [cleanup-and-problems.md](cleanup-and-problems.md) |
