# Real-service tests (gap T58)

`tests/integration/test_real_services.py` runs each cloud connector against a real account. A
test runs only when its service's `PII_TEST_<SERVICE>_*` variables are set; otherwise it is
skipped and says which variables it needs. CI sets none of them.

**Test accounts only.** Use an account, site, folder, bucket prefix or mailbox made for testing,
holding invented data. Never point a test at one that holds customer or personal data: every
connector only reads, but a run reads everything in the location.

## What each test checks

1. **Test Connection**: the location lists at least one supported asset and the first one reads.
2. **A run** into a throwaway store completes, with no failed asset and at least one scanned.
3. **A second run** skips every unchanged file (Salesforce records are read again, by design).
4. With `PII_TEST_<SERVICE>_PLANTED_EMAIL` set to an invented address you put in a test file or
   record: the address is found by its fingerprint (the data-subject lookup) and appears in no
   table of the store.

Failures report counts and fixed codes only, never a value or a file name. Nothing is written to
the service. Secrets are read from the environment into memory for the test, never into a file.

## Preparing a location

- Put one or two small files of supported types (`.txt`, `.docx`, `.pdf`...) in the test folder,
  and nothing the scanner cannot read: a test fails on any failed asset.
- For step 4, include an invented address such as `t58.planted@example.com` in one of them.
- Don't change the files between the two runs of one test.

## Variables

Required variables are in bold; a test is skipped until all of them are set.

| Service | Variables |
|---|---|
| Salesforce | **`PII_TEST_SALESFORCE_LOGIN_URL`** (My Domain, https), **`_CLIENT_ID`**, **`_CLIENT_SECRET`**; `_REFRESH_TOKEN_FILE` (signed in; else client credentials), `_INCLUDE` (object API names, comma-separated; default `Contact`), `_FILES=1` (Files too, gap T54b), `_PLANTED_EMAIL` |
| HubSpot | **`PII_TEST_HUBSPOT_ACCESS_TOKEN`** (a private app's token, read scopes only); `_INCLUDE` (object names, comma-separated; default `contacts`), `_API_URL`, `_PLANTED_EMAIL` |
| Outreach | **`PII_TEST_OUTREACH_CLIENT_ID`**, **`_CLIENT_SECRET`**, **`_REFRESH_TOKEN_FILE`** (from a sign-in; rewritten with each rotated token), **`_REDIRECT_URI`** (the callback URL the sign-in used); `_INCLUDE` (default `prospects`), `_API_URL`, `_PLANTED_EMAIL` |
| Slack | **`PII_TEST_SLACK_BOT_TOKEN`** (an internal test app, added to a test channel); `_INCLUDE` (channel names; default all the app is in), `_MONTHS` (default 1), `_FILES` (default 1), `_PLANTED_EMAIL`. The current month is read again on the second run, by design |
| Highspot | **`PII_TEST_HIGHSPOT_API_URL`** (the instance's, https), **`_CLIENT_KEY`**, **`_CLIENT_SECRET`** (a test user's, with view access to a test spot); `_INCLUDE` (spot titles), `_PLANTED_EMAIL`. The first run against a real instance checks the API shapes the connector assumes |
| Firebase | **`PII_TEST_FIREBASE_PROJECT_ID`**, **`_CREDENTIALS_FILE`** (a test project's service account JSON key, viewer roles only); `_PARTS` (comma-separated: firestore, users, storage, realtime_database; default all), `_DATABASE_URL`, `_STORAGE_BUCKET`, `_PLANTED_EMAIL`. The first run against a real project checks the API shapes the connector assumes |
| SAP S/4HANA | **`PII_TEST_S4HANA_BASE_URL`** (a test system, https); Basic: `_USERNAME`, `_PASSWORD`; or OAuth 2.0 client credentials: `_TOKEN_URL`, `_CLIENT_ID`, `_CLIENT_SECRET`; `_ODATA_VERSION` (`v2` by default or `v4`); `_SERVICES` (comma-separated exact paths; required for V4, V2 defaults to the Business Partner API), `_SAP_CLIENT`, `_INCLUDE` (entity sets), `_PLANTED_EMAIL`. The first run against a real system checks the selected OData shapes the connector assumes |
| SAP SuccessFactors | **`PII_TEST_SUCCESSFACTORS_API_URL`** (a test instance's API host), **`_COMPANY_ID`**; SAML bearer: `_CLIENT_ID` (the API key), `_USER_ID`, `_PRIVATE_KEY_FILE`; or Basic: `_USERNAME`, `_PASSWORD`; `_ENTITIES` (default User, PerEmail), `_PLANTED_EMAIL`. The first run checks the SAML assertion SuccessFactors accepts |
| SAP HANA | **`PII_TEST_HANA_URL`** (`hana://` URL for a disposable test tenant; port 443 for HANA Cloud); install the `hana` extra. The test creates synthetic row/column tables in the user's own schema, requiring CREATE TABLE and SELECT there, then drops them. Never point it at production or a schema with customer data |
| SAP tables (RFC) | **`PII_TEST_SAP_RFC_BASE_URL`** (https, scheme, host and port), **`_CLIENT`**, **`_USER`**, **`_PASSWORD`** (a test system's RFC user, display authorizations only); `_TABLES` (comma-separated; default `KNA1`), `_PLANTED_EMAIL` (in ADR6 if you list it). The first run against a real system checks the SOAP shapes the connector assumes |
| SharePoint Online | **`PII_TEST_SHAREPOINT_TENANT_ID`**, **`_CLIENT_ID`**, **`_CLIENT_SECRET`**, **`_SITE_HOSTNAME`**; `_SITE_PATH` (e.g. `sites/T58`), `_DRIVE` (default `Documents`), `_FOLDER`, `_REFRESH_TOKEN_FILE`, `_PLANTED_EMAIL` |
| OneDrive | **`PII_TEST_ONEDRIVE_TENANT_ID`**, **`_CLIENT_ID`**, **`_CLIENT_SECRET`**, **`_USER`**, **`_FOLDER`** (a test folder: required, so a whole drive is never read); `_REFRESH_TOKEN_FILE`, `_PLANTED_EMAIL` |
| Microsoft 365 Mail | **`PII_TEST_M365MAIL_TENANT_ID`**, **`_CLIENT_ID`**, **`_CLIENT_SECRET`**, **`_MAILBOX`** (a test mailbox); `_SINCE_DAYS` (default 7), `_REFRESH_TOKEN_FILE`, `_PLANTED_EMAIL` |
| Google Drive | **`PII_TEST_GDRIVE_FOLDER_ID`** (a test folder: required); then either `_CREDENTIALS_FILE` (a service account's JSON key) or `_CLIENT_ID`, `_CLIENT_SECRET` and `_REFRESH_TOKEN_FILE` (signed in); `_DRIVE_ID`, `_SUBJECT`, `_PLANTED_EMAIL` |
| S3 | **`PII_TEST_S3_BUCKET`**; `_PREFIX` (recommended: a test prefix), `_REGION`, `_ENDPOINT_URL` (S3-compatible stores), `_ACCESS_KEY_ID` and `_SECRET_ACCESS_KEY` (else the default credential chain), `_PLANTED_EMAIL` |

A refresh token file holds the token on one line, readable only by you (`chmod 600`). When the
provider rotates the token during the test (Salesforce revokes the old one), the new token is
written back to the file, so the next run still works.

## Running

```bash
export PYTHONPATH=$PWD/src
export PII_TEST_S3_BUCKET=my-test-bucket PII_TEST_S3_PREFIX=t58/ PII_TEST_S3_REGION=us-east-1
pytest tests/integration/test_real_services.py -rs     # -rs shows why the others were skipped
pytest tests/integration/test_real_services.py -k s3   # one service
```

The same checks also run against the local fakes on every `pytest`
(`test_the_checks_against_the_fake_salesforce_org`, `..._fake_hubspot_account`,
`..._fake_outreach_org`, `..._fake_slack_workspace`, `..._fake_highspot_instance`,
`test_the_checks_against_a_mocked_s3_bucket`),
so the real-service tests stay in step with the connectors.

Not covered here: SFTP and SharePoint Server (on-premises servers, tested against local
servers), and the databases (run against real servers in Docker with their own `PII_TEST_*_URL`).
