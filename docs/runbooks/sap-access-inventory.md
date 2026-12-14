# SAP access and workload inventory

Complete one copy for each SAP tenant or system before enabling a real scan. The inventory feeds
the source job, least-privilege review, live compatibility checks, and capacity qualification.
Do not put passwords, tokens, private keys, certificate private material, connection strings, or
personal data in this document. Record secret-manager references only.

Status: `draft` / `owner-reviewed` / `approved-for-sandbox` / `approved-for-production`

## 1. System identity and owners

| Field | Value |
|---|---|
| SAP product and edition | |
| Product release / support pack | |
| Tenant, system ID, and client (use approved aliases where needed) | |
| Region and deployment model (public cloud / private cloud / on-premises) | |
| Environment (development / QA / UAT / production) | |
| SAP Basis owner and contact | |
| Application or data owner and contact | |
| Security / IAM approver | |
| Privacy or HR approver (if applicable) | |
| Scanner deployment and network zone | |
| Data residency / processing boundary | |

## 2. Connector and protocol decision

Complete the section for each access path in scope. Mark unused paths `not in scope` and explain
why. Keep the product-specific protocol visible; a shared SAP label does not establish support.

### S/4HANA released OData APIs

| Field | Value |
|---|---|
| System base URL (hostname/port only; no credentials or query) | |
| SAP client | |
| OData version (V2 or V4) for each selected API | |
| Activated service paths and API release (record exact protocol per service) | |
| Approved entity sets by service | |
| Required filters, stable ordering, count support | |
| Delta token / change tracking support, including deletions | |
| Authentication method and secret-manager reference | |
| TLS trust chain and certificate rotation owner | |
| Communication arrangement or display role | |
| Cross-origin continuation behavior verified | |

### SuccessFactors OData

| Field | Value |
|---|---|
| API data-center host and OData version | |
| Company ID (approved alias if needed) | |
| Approved entities and effective-dating behavior | |
| Entity-specific filters, stable ordering, count support | |
| Delta token / change tracking support, including deletions | |
| Authentication method (SAML bearer / other approved method) | |
| API client ID reference and private-key secret reference | |
| API user and role-based permission set | |
| Certificate rotation owner / expiry | |
| Tenant request limits and Retry-After behavior | |

### SAP HANA SQL

| Field | Value |
|---|---|
| HANA version and deployment (on-premises / HANA Cloud) | |
| Host, SQL port, tenant database alias | |
| Driver / SQLAlchemy dialect versions | |
| Read replica or primary; replica lag measurement available | |
| Approved schemas, tables, and views | |
| Key columns suitable for bounded keyset reads | |
| Snapshot, log, or change-capture options available | |
| Read-only user and per-schema SELECT grants | |
| Catalog views available for metadata and row estimates | |
| TLS trust store and certificate owner | |
| hdbcli license and redistribution review owner | |

### ECC / S/4 ABAP through RFC or SOAP

| Field | Value |
|---|---|
| SAP release, kernel, and ICM version | |
| SOAP-RFC endpoint host/port and active service | |
| Approved function modules and table list | |
| `RFC_READ_TABLE` approved for this data and volume? | |
| Alternative released API / CDS / ODP / controlled export | |
| `S_RFC` function-group scope | |
| `S_TABU_DIS` authorization groups or `S_TABU_NAM` table scope | |
| HR tables in scope and named HR approval | |
| SNC / SAProuter requirements (if applicable) | |
| RFC user and secret-manager reference | |

## 3. Data scope and privacy approvals

| Field | Value |
|---|---|
| Business domains in scope | |
| Exact services / entities / schemas / tables approved | |
| Explicit exclusions and reason | |
| Custom Z* / Y* tables approved | |
| HR / employee data scope and HR owner approval reference | |
| Health, payment-card, government ID, or other regulated scope | |
| Read-only authorization evidence / role export reference | |
| Personal data residency and scanner-processing boundary | |
| Retention and deletion policy reference | |
| Test data source (synthetic / approved planted records) | |

Do not treat example table names in the SAP connector specification or runbooks as proof that a
table exists, is authorized, or is approved for scanning in this system.

## 4. Workload and operating budget

Use estimates from SAP owners or source profiling; distinguish measured facts from estimates.

| Measure | Estimate / measured value | Source and date |
|---|---:|---|
| Number of approved services / entities / tables | | |
| Records per object (min / median / max) | | |
| Total records in approved scope | | |
| Typical and maximum record / response size | | |
| Expected bytes per full scan | | |
| Change rate per day and peak period | | |
| Maximum requests per minute / concurrent requests | | |
| Page-size limit or recommended page size | | |
| Allowed scan window and time zone | | |
| Maximum scan duration / completion deadline | | |
| SAP-side DB, dialog, work-process, or API budget | | |
| Scanner worker and memory budget (existing worker pool) | | |
| Retry-After and long-deferral expectations | | |
| Production pause / stop / rollback owner | | |

Do not infer physical capacity from the aggregate 500 TB / 2,000 TB campaign target. Qualify each
SAP source against its own provider and owner-approved limits.

## 5. Sandbox validation record

Run the connector's opt-in real-service test using a dedicated least-privilege identity and
synthetic or approved planted data. Store test logs by run ID in the approved evidence location;
do not attach raw response bodies or personal values here.

| Check | Result (`pass` / `fail` / `not run`) | Run ID / evidence reference | Owner |
|---|---|---|---|
| TLS trust and endpoint identity | | | |
| Authentication and secret rotation | | | |
| Authorized metadata discovery | | | |
| Deliberately unauthorized service / entity behavior | | | |
| Pagination and continuation behavior | | | |
| Permission-denied and throttling behavior | | | |
| Bounded-page recovery / expired cursor behavior | | | |
| Snapshot or change-tracking claim and evidence | | | |
| Read-only behavior and audit events | | | |
| Source-side load and approved scan window | | | |
| Deletion / revocation and result visibility | | | |
| Cleanup of synthetic / planted data | | | |

Compatibility claims apply only to the product release, API or driver version, authentication
mode, and deployment type recorded above. A fake-server test is not live compatibility evidence.

## 6. Approval record

| Approver | Role | Decision | Date | Evidence / ticket |
|---|---|---|---|---|
| | SAP Basis | | | |
| | Application / data owner | | | |
| | Security / IAM | | | |
| | Privacy / HR (when applicable) | | | |
| | Service owner | | | |

Production activation requires all applicable approvals, passing sandbox evidence, an explicit
scan scope, and an owner-approved source budget. Unresolved fields remain rollout dependencies;
they must not be replaced with assumptions in a job file or support claim.
