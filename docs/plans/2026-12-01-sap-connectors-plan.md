# SAP connectors (gap T102-T105)

> **Historical implementation plan.** This captures the original design decisions made on
> 2026-12-01; its connector details below are not a statement of current behavior. It is
> superseded by the maintained [SAP connector specification](../specs/sap-connector-spec.md) and
> product runbooks. In particular, the current implementation adds bounded streaming and recovery
> for OData/HANA, value-free keyed record identities, common capability and execution plans,
> provider budgets and coverage reporting. RFC defaults exclude HR tables, require explicit
> approval for PA* scope, and remain restart-only/partial for multipage reads. None of the fake
> service results is live SAP compatibility evidence. Consult the spec for the current backlog,
> acceptance criteria and rollout gates before changing or enabling a connector.

Asked 2026-12-01: "then I like to create another connector for SAP". Asked which SAP systems, the
user chose all four offered: S/4HANA through OData, SuccessFactors, the SAP HANA database, and
ECC / S/4 tables through RFC. Two decisions followed:
- **HANA ships as an optional `hana` extra** (hdbcli + sqlalchemy-hana), not in the default image.
- **RFC goes over https through SAP's SOAP-RFC service**, not PyRFC and the NW RFC SDK.

Each connector reads only and fails with fixed codes. None stores a value, a credential or a
record's key. The user's SAP logo (web/src/assets/connectors/sap.png) is on all four cards.
None is run against a real SAP system yet: each has a fake-server test suite and a real-account
test (`PII_TEST_<SERVICE>_*`, skipped unless set).

## T102 S/4HANA business data through OData (`kind: s4hana`)

- **What.** SAP's released OData v2 APIs over https. The default is the Business Partner API
  (`/sap/opu/odata/sap/API_BUSINESS_PARTNER`), which holds business partners, customers,
  suppliers, their addresses, email addresses, phone numbers and bank details. `services` names
  others.
- **Assets.** One per entity set of each service, listed from the service document
  (`GET <service>/?$format=json`, `d.EntitySets`), with include/exclude on entity set names.
- **Rows.** Each entity set is read as a table (sql.rows_result).
  - Columns come from the first record's properties.
  - `__metadata` is dropped, and so are navigation properties (`__deferred`).
  - `sampled`: the first `sample_rows` records (`$top`). OData v2 has no random order.
  - `full`: pages through `d.__next`, or `$skip` when it is absent.
  - `metadata_only`: property names only, from one record. No `$metadata` XML is parsed.
  - Counts come from `<set>/$count`.
- **Sign-in.** Either Basic, with a communication user and password, or OAuth 2.0 client
  credentials (a token URL, a client ID and a secret).
  - An optional `sap_client` adds `sap-client=<NNN>`.
  - The credentials go only to `base_url`, and the token request only to `token_url`. Both must
    be https.
  - Redirects are never followed (connectors/http.py).
- **Codes.** `s4hana_*`.

## T103 SuccessFactors employee data (`kind: successfactors`)

- **What.** The SuccessFactors OData v2 API (`<api_url>/odata/v2`). The API host must be one of
  SAP's SuccessFactors hosts: `*.successfactors.com`, `*.successfactors.eu`, `*.sapsf.com`,
  `*.sapsf.eu` or `*.sapsf.cn`.
- **Assets.** One per entity. The default entities are User, PerPerson, PerPersonal, PerEmail,
  PerPhone, PerAddressDEFLT, PerNationalId, PerEmergencyContacts, EmpEmployment and EmpJob.
  `entities` names others.
- **Rows.** Read the same way as T102: the same OData reader (connectors/odata.py), rows as
  tables, sampled, full or metadata_only.
- **Sign-in.** One of two methods:
  - **OAuth 2.0 SAML bearer.** Needs the company ID, the API key (client ID), a user ID and the
    X.509 private key registered with the OAuth client. The SAML 2.0 assertion is built and
    signed here (RSA-SHA256, exclusive canonical form produced directly, enveloped signature),
    then exchanged at `<api_url>/oauth/token`. The private key is never sent;
    `/oauth/idp` is never used.
  - **Basic.** `username@companyId` and a password. SAP is retiring Basic for the API, so the
    runbook says so.
- **Codes.** `successfactors_*`.

## T104 SAP HANA tables (`sql` engine `hana`)

- **What.** HANA (on-premise or HANA Cloud) through the SQL connector, as one more engine:
  `engine: hana` in the saved form and `hana://` URLs in job files.
- **Driver.** The `hana` extra installs hdbcli (SAP's driver, under SAP's developer licence)
  and sqlalchemy-hana. It is not in the default image; `EXTRAS="... hana"` adds it. The runbook
  carries the licence note for legal review, as DB2 for i does for JTOpen's IPL.
- **Reading.**
  - Every transaction runs `SET TRANSACTION READ ONLY`.
  - Sampled, full and metadata_only work as for the other engines.
  - A large table's row count is estimated from `M_TABLES.RECORD_COUNT`, then sampled with
    `TABLESAMPLE SYSTEM` (column tables).
  - Binary and spatial columns are skipped, as for the other engines.
- **TLS.** `encrypt=true` and `sslValidateCertificate=true` by default. HANA Cloud listens on
  port 443.
- **Testing.** Unit tests with fakes; `PII_TEST_HANA_URL` runs against a real HANA, skipped
  unless set.
- **Built (decisions made while building, 2026-12-01).**
  - A row table is sampled with a `RAND()` filter: TABLESAMPLE reads column tables only. Without
    the right to read `M_TABLES`, a table is counted exactly.
  - In the saved form the database field is the schema to read (HANA Cloud has no database name
    to give, and a tenant has its own SQL port); the Schemas field adds more.
  - The catalog has its own "SAP HANA" card with the SAP logo (the user asked for it,
    2026-12-01). It opens the SQL form with engine hana. A saved source whose engine is hana is
    that card's connection, not the "SQL database" card's (a card's `preset`, Sources.tsx).

## T105 ECC / S/4 tables through RFC over SOAP (`kind: sap_rfc`)

- **What.** ABAP tables read with the function module RFC_READ_TABLE, called over https at
  SAP's SOAP-RFC service (`<base_url>/sap/bc/soap/rfc?sap-client=<NNN>`). No SAP SDK or driver
  is needed. Basis activates the `/sap/bc/soap/rfc` ICF service. The RFC user needs S_RFC (for
  RFC_READ_TABLE, DDIF_FIELDINFO_GET and their function groups) and S_TABU_DIS / S_TABU_NAM
  (display) for the tables.
- **Assets.** One per table. The default tables are KNA1, LFA1, ADRC, ADR6, ADR2, BUT000,
  PA0002, PA0006, PA0009 and PA0105. `tables` names others.
- **Reading.**
  - Field definitions come from DDIF_FIELDINFO_GET, which gives the key fields, lengths and
    types.
  - RFC_READ_TABLE returns rows of at most 512 characters, so the fields are read in chunks that
    fit. Every chunk carries the key fields, and the chunks are joined by key, never by
    position.
  - `sampled`: `ROWCOUNT`. `full`: `ROWSKIPS` pages. `metadata_only`: field names only.
  - Rows are read as tables (sql.rows_result). Raw (binary) fields are skipped.
- **XML.** SOAP answers are parsed with defusedxml, which is already a dependency. A body with a
  DTD is refused.
- **Sign-in.** Basic, with an RFC user and password. The credentials go only to `base_url`, over
  https.
- **Codes.** `sap_rfc_*`.

## Order and delivery

T102 and T103 share connectors/odata.py and are built together. T104 and T105 are built beside
them. All four go on one branch, `feat/sap-connectors`, stacked on `feat/firebase-connector`
(PR #100), and land as one PR.
