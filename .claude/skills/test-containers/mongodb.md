# MongoDB (gap T56)

```bash
docker run -d --name pii-test-mongo -e MONGO_INITDB_ROOT_USERNAME=root \
  -e MONGO_INITDB_ROOT_PASSWORD=pw -p 127.0.0.1:27018:27017 mongo:7
docker exec pii-test-mongo mongosh -u root -p pw --quiet --eval 'db.runCommand({ping:1})'
export PII_TEST_MONGODB_URL='mongodb://root:pw@127.0.0.1:27018/?authSource=admin'
pytest tests/integration/test_mongodb_connector.py -q
```

Needs the `mongodb` extra (pymongo). Port 27018 avoids a MongoDB the user may run on 27017.
