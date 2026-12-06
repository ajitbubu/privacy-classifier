# A normal rebuild

1. Say which commit you build and what it adds since what runs now
   (`docker compose -f deploy/compose.yaml ps`, `git log --oneline <running>..<target>`).
2. The environment, exported for every `build` and `up`:

   ```bash
   export PII_SECRETS_DIR=<main checkout>/deploy/secrets
   export PII_IMAGE=privacy-classifier:latest
   export PII_NER_PROVIDER=gliner2
   export PII_MODEL_DIR=<the gliner2-pii model directory>
   export PII_ADAPTER_DIR=<the released adapter directory>
   export PII_UI_HOSTS="localhost:8443,127.0.0.1:8443" PII_HTTPS_PORT="127.0.0.1:8443"
   export PII_EXTRAS="gliner2 postgres s3 sftp columnar msg mysql mongodb oracle mssql spserver hana heic dicom doc ppt"
   ```

3. Build (minutes; run it in the background):

   ```bash
   docker compose -f deploy/compose.yaml -p privacy-classifier build api
   ```

4. Migrate if needed ([migrations.md](migrations.md)), then start:

   ```bash
   docker compose -f deploy/compose.yaml -p privacy-classifier up -d --no-deps api worker
   ```

   To leave the worker off: `up --no-start --no-deps worker`; it starts later with
   `docker start privacy-classifier-worker-1`.

Then [verify.md](verify.md).
