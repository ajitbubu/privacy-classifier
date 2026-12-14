# MySQL and MariaDB (gap T57)

```bash
docker run -d --name pii-test-mysql -e MYSQL_ROOT_PASSWORD=pw -e MYSQL_DATABASE=piitest \
  -p 127.0.0.1:33061:3306 mysql:8.4
docker run -d --name pii-test-mariadb -e MARIADB_ROOT_PASSWORD=pw -e MARIADB_DATABASE=piitest \
  -p 127.0.0.1:33062:3306 mariadb:11
docker exec pii-test-mysql mysqladmin ping -ppw         # about 20 s before it answers
export PII_TEST_MYSQL_URL=mysql+pymysql://root:pw@127.0.0.1:33061/piitest
export PII_TEST_MARIADB_URL=mariadb+pymysql://root:pw@127.0.0.1:33062/piitest
pytest tests/integration/test_sql_connector.py tests/integration/test_transform.py -q
```

Needs the `mysql` extra (PyMySQL).
