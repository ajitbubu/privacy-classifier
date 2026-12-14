"""SQL connector (gap T10; sampling contract A1, metadata-only A9, gap O1, O2).

One asset per table (or view). Three modes:

  sampled (default)  newest rows by primary key + random rows, sample_rows in
                     all; a table no bigger than that is read whole. Coverage
                     is "full" or "sampled:<read>/<total>". A sampled table is
                     never a full read, so its findings are reported as
                     unverified and never as gone (diff.py).
                     On PostgreSQL a table the catalogue estimates at over
                     EXACT_COUNT_LIMIT rows is neither counted nor sorted: the
                     total is the estimate, written "sampled:<read>/~<total>",
                     and random rows come from TABLESAMPLE SYSTEM, so a large
                     table is not read in full twice a run. On MySQL and
                     MariaDB (gap T57) the estimate is information_schema's
                     TABLE_ROWS and random rows are those a RAND() filter keeps:
                     not counted or sorted whole, but read once. On Oracle (gap
                     T61) the estimate is ALL_TABLES.NUM_ROWS (the optimizer's
                     statistics) and random rows a DBMS_RANDOM filter keeps. On
                     SQL Server (gap T62) the estimate is sys.partitions' row count
                     and random rows a RAND(CHECKSUM(NEWID())) filter keeps. On SAP
                     HANA (gap T104) the estimate is SYS.M_TABLES.RECORD_COUNT; a
                     column table's random rows come from TABLESAMPLE SYSTEM, a row
                     table's from a RAND() filter. Without the right to read M_TABLES
                     a table is counted, as one with no estimate is.
  full               every row (still split into documents of MAX_CHARS). A table whose
                     rows would pass MAX_CELLS is read in parts (gap T115): key ranges
                     of at most MAX_CELLS cells, each in its own short transaction
                     (TableParts), when it has a primary key or a unique key on NOT
                     NULL columns; without one it is refused, sql_table_too_large.
  metadata_only      column names only, no values read. Name matches are kept
                     in the asset's metadata as name-based candidates with tier
                     NAME_BASED_CANDIDATE; they are never findings, so reports
                     and alerts never count them as detections.

Tables are re-read every run (gap O1): a database changes in place, and the
catalogue gives no cheap, reliable change token.

Safety:
- Table and column names come from reflection and are quoted by SQLAlchemy;
  no SQL is built from strings.
- The connection is read-only where the engine allows it (SQLite query_only,
  PostgreSQL default_transaction_read_only, MySQL and MariaDB SET SESSION
  TRANSACTION READ ONLY, Oracle SET TRANSACTION READ ONLY at every transaction's
  start, and so SAP HANA, gap T104) and statements time out on PostgreSQL, MySQL
  (max_execution_time, reads only), MariaDB (max_statement_time), Oracle
  (python-oracledb's call_timeout, each round trip) and SAP HANA (hdbcli's
  communicationTimeout, each round trip). SQL Server (gap T62) has no read-only session:
  every commit is refused, so nothing the scanner runs is ever committed (a
  transaction ends rolled back), and pymssql's query timeout applies.
- Binary columns (BLOB, BYTEA, VARBINARY...) are skipped and listed.
- The connection URL holds a password, so it is read from a secret file and
  never logged; errors carry fixed codes only.
- Only drivers that are installed work: SQLite (built in), PostgreSQL (the
  `postgres` extra) and MySQL or MariaDB through PyMySQL (the `mysql` extra,
  gap T57; a mysql:// or mariadb:// URL with no driver named uses it, never
  the GPL mysqlclient) and Oracle through python-oracledb in thin mode (the
  `oracle` extra, gap T61; no Oracle Client libraries) and SQL Server through
  pymssql (the `mssql` extra, gap T62; LGPL, its wheels bundle FreeTDS) and SAP
  HANA through sqlalchemy-hana and hdbcli (the `hana` extra, gap T104; hdbcli is
  under SAP's developer licence, not an open-source one).
- SAP HANA's TLS (gap T104): encrypt=true and sslValidateCertificate=true unless
  the URL says otherwise; hdbcli reads its property names in any case, so the
  connector does too, and a URL naming one twice is refused.
- SQL Server's TLS (gap T62): the URL's `encrypt` is verify (the default: the
  certificate checked against the system's authorities, or `tls_ca`, and its
  name), require (encrypted, not checked) or off. FreeTDS checks a certificate
  only when a config file names the authorities, so for verify the connector
  writes one (a private file, a section per server; FREETDSCONF points at it)
  and connects by its section's name.
- Oracle's TLS (gap T61): SQLAlchemy builds its own connect descriptor with
  PROTOCOL=TCP and drops a `protocol` option, so the descriptor is built here,
  from the URL's host, port and service name (or SID) with `protocol=tcps` and
  `ssl_server_dn_match` honoured. A URL with neither a service name nor a SID
  (a TNS alias) is refused: its encryption could not be known.
"""

import fnmatch
import hashlib
import math
import os
import re
import ssl
import tempfile
import threading
import time
import warnings
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

import sqlalchemy as sa

from ..extract.core import MAX_CELLS, _batched, table_segments
from ..schema import Document, RecordIdentity, ScanError
from .base import AssetReadError, AssetRef, Part, Parts, SourceError, read_secret
from .sap_contract import SAP_HANA_SQL, SapCapabilities

STATEMENT_TIMEOUT_MS = 60_000
EXACT_COUNT_LIMIT = 1_000_000  # above this estimate, no count(*), no sort
# gap T142 (infra R10): a read waits this long, asking again every REPLICA_POLL_SECONDS, for a
# replica lagging past the job's max_replica_lag_seconds, then the table fails (read next run).
REPLICA_WAIT_SECONDS = 60
REPLICA_POLL_SECONDS = 5
_sleep = time.sleep
MYSQL = ("mysql", "mariadb")  # SQLAlchemy's dialect names for MySQL and MariaDB (gap T57)
ORACLE_OPTIONS = ("protocol", "ssl_server_dn_match")  # read here, never passed on (gap T61)
MSSQL_OPTIONS = ("encrypt", "tls_ca")  # read here, never passed on (gap T62)
# gap T104: hdbcli's properties the connector sets itself, in lower case (hdbcli ignores case)
HANA_OPTIONS = ("encrypt", "sslvalidatecertificate", "connecttimeout", "communicationtimeout")
LOGIN_TIMEOUT_S = 15
_TDS_LOCK = threading.Lock()
_TDS_SECTIONS: dict[str, str] = {}
_TDS_DIR: list[str] = []
SAMPLE_OVERDRAW = 3  # TABLESAMPLE picks pages, not rows: ask for more than needed
# gap T115: cells a part of a table read in parts holds; a tenth of the one-read cap, so a
# worker's memory stays near 100 MB a part rather than the cap's
PART_CELLS = 100_000

# Column-name rules for metadata_only mode, matched against the name's
# lower-case words (split on anything that is not a letter or digit).
NAME_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("IN_AADHAAR", re.compile(r"\b(aadhaa?r|aadhar|uidai)\b")),
    ("IN_PAN", re.compile(r"\bpan( (no|num|number|card))?$|^pan\b")),
    ("IN_GSTIN", re.compile(r"\bgstin\b|\bgst (no|num|number)\b")),
    ("IN_UPI_ID", re.compile(r"\bupi\b|\bvpa\b")),
    ("IN_UAN", re.compile(r"\buan\b")),
    ("IN_ABHA", re.compile(r"\babha\b")),
    ("IN_VOTER_ID", re.compile(r"\b(voter|epic)( id| no| number)?\b")),
    ("ROUTING_NUMBER", re.compile(r"\bifsc\b|\brouting\b")),
    ("US_SSN", re.compile(r"\bssn\b|\bsocial security\b")),
    ("PASSPORT", re.compile(r"\bpassport\b")),
    ("DRIVERS_LICENSE", re.compile(r"\bdriv(ing|ers?) licen[cs]e\b|\bdl (no|number)\b")),
    ("PAYMENT_CARD", re.compile(r"\b(card|cc) (no|num|number)\b|\bcredit card\b")),
    ("BANK_ACCOUNT", re.compile(r"\b(bank )?(account|acct|a c) (no|num|number)\b|\biban\b")),
    ("EMAIL", re.compile(r"\be ?mail\b")),
    ("PHONE", re.compile(r"\b(phone|mobile|msisdn|telephone|contact (no|number))\b")),
    ("DATE_OF_BIRTH", re.compile(r"\b(dob|date of birth|birth ?date)\b")),
    ("ADDRESS", re.compile(r"(?<!ip )(?<!mail )\b(address|addr|street)\b")),
    ("POSTAL_CODE", re.compile(r"\b(pin ?code|zip( code)?|postal code|postcode)\b")),
    ("PERSON", re.compile(r"\b(first|last|middle|full|given|family|sur) ?name\b|^name$")),
    ("IP_ADDRESS", re.compile(r"\bip( address|addr)?\b")),
]


def name_candidates(column: str) -> list[str]:
    words = " ".join(re.findall(r"[a-z0-9]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", column).lower()))
    return [entity for entity, pattern in NAME_RULES if pattern.search(words)]


def _random(dialect: str) -> Any:
    if dialect in ("mysql", "mariadb"):
        return sa.func.rand()
    if dialect == "mssql":  # a float per row, so it also filters (gap T62)
        return sa.func.rand(sa.func.checksum(sa.func.newid()))
    if dialect == "oracle":
        return sa.literal_column("dbms_random.value")
    if dialect == "hana":  # gap T104: a float per row in [0, 1)
        return sa.func.rand()
    return sa.func.random()  # sqlite, postgresql


def hana_args(url: sa.engine.URL) -> tuple[sa.engine.URL, dict[str, Any]]:
    """gap T104: a SAP HANA URL without the options the connector sets, and hdbcli's connect
    arguments for them: encrypted, the certificate checked, unless the URL turns either off;
    a time limit on the login and on each round trip. SourceError: sql_url_invalid."""
    given: dict[str, str] = {}
    for key, value in url.query.items():
        if key.lower() in HANA_OPTIONS:
            if key.lower() in given or not isinstance(value, str):  # named twice
                raise SourceError("sql_url_invalid")
            given[key.lower()] = value.lower()
    encrypt = given.get("encrypt", "true")
    validate = given.get("sslvalidatecertificate", encrypt)
    if (not url.host or encrypt not in ("true", "false") or validate not in ("true", "false")
            or (encrypt, validate) == ("false", "true")):
        raise SourceError("sql_url_invalid")
    args: dict[str, Any] = {"encrypt": encrypt, "sslValidateCertificate": validate,
                            "connectTimeout": str(LOGIN_TIMEOUT_S * 1000),
                            "communicationTimeout": str(STATEMENT_TIMEOUT_MS)}
    return url.difference_update_query([k for k in url.query if k.lower() in HANA_OPTIONS]), args


def mysql_driver(url: sa.engine.URL) -> sa.engine.URL:
    """gap T57: a mysql:// or mariadb:// URL with no driver named uses PyMySQL (MIT), not
    SQLAlchemy's default, mysqlclient (GPL). gap T61: oracle:// uses python-oracledb."""
    if url.drivername in MYSQL:
        return url.set(drivername=f"{url.drivername}+pymysql")
    if url.drivername == "oracle":
        return url.set(drivername="oracle+oracledb")
    if url.drivername == "mssql":  # gap T62: pymssql, not SQLAlchemy's default pyodbc
        return url.set(drivername="mssql+pymssql")
    return url


def _system_ca() -> str:
    paths = ssl.get_default_verify_paths()
    for candidate in (paths.cafile, paths.openssl_cafile):
        if candidate and os.path.isfile(candidate):
            return candidate
    raise SourceError("sql_tls_ca_missing")


def tds_section(host: str, port: int, ca: str) -> str:
    """gap T62: the name of a FreeTDS config section that connects to host:port with TLS and
    checks the certificate against `ca` and the host name. The sections live in one private
    file (0600, in a 0700 folder) that FREETDSCONF names for this process."""
    if any(c in f"{host}{ca}" for c in "\r\n[];#") or not host or not os.path.isfile(ca):
        raise SourceError("sql_url_invalid")
    name = "pii-" + hashlib.sha256(f"{host}\0{port}\0{ca}".encode()).hexdigest()[:20]
    with _TDS_LOCK:
        if name not in _TDS_SECTIONS:
            _TDS_SECTIONS[name] = (f"[{name}]\n\thost = {host}\n\tport = {port}\n"
                                   f"\tencryption = require\n\tca file = {ca}\n"
                                   "\tcheck certificate hostname = yes\n")
            if not _TDS_DIR:
                _TDS_DIR.append(tempfile.mkdtemp(prefix="pii-freetds-"))  # 0700
            path = os.path.join(_TDS_DIR[0], "freetds.conf")
            fd, staged = tempfile.mkstemp(dir=_TDS_DIR[0])  # 0600
            with os.fdopen(fd, "w") as handle:
                handle.write("".join(_TDS_SECTIONS.values()))
            os.replace(staged, path)
            os.environ["FREETDSCONF"] = path
    return name


def mssql_args(url: sa.engine.URL) -> dict[str, Any]:
    """gap T62: pymssql's connect arguments for a SQL Server URL's TLS and limits.
    SourceError: sql_url_invalid, sql_tls_ca_missing."""
    query = dict(url.query)
    encrypt = query.get("encrypt", "verify")
    if encrypt not in ("verify", "require", "off") or not url.host or \
            ("tls_ca" in query and encrypt != "verify"):
        raise SourceError("sql_url_invalid")
    args: dict[str, Any] = {"timeout": STATEMENT_TIMEOUT_MS // 1000,
                            "login_timeout": LOGIN_TIMEOUT_S, "read_only": True}
    if encrypt == "verify":
        ca = query.get("tls_ca") or _system_ca()
        port = url.port or 1433
        args.update(host=tds_section(url.host, port, str(ca)), port=str(port))
    else:
        args["encryption"] = encrypt
    return args


def oracle_dsn(url: sa.engine.URL) -> str:
    """gap T61: the connect descriptor for an Oracle URL, with its TLS options honoured
    (SQLAlchemy's own drops them). SourceError: sql_url_invalid, sql_driver_missing."""
    query = dict(url.query)
    protocol = query.get("protocol", "tcp")
    match = query.get("ssl_server_dn_match", "true")
    service = query.get("service_name")
    if (protocol not in ("tcp", "tcps") or match not in ("true", "false") or not url.host
            or not (service or url.database) or (service and url.database)):
        raise SourceError("sql_url_invalid")
    try:
        import oracledb
    except ImportError:
        raise SourceError("sql_driver_missing") from None
    try:
        params = oracledb.ConnectParams(
            host=url.host, port=url.port or 1521, service_name=service,
            sid=None if service else url.database, protocol=protocol,
            ssl_server_dn_match=match == "true")
    except oracledb.Error:
        raise SourceError("sql_url_invalid") from None
    return str(params.get_connect_string())


def _estimate(conn: sa.Connection, table: sa.Table) -> tuple[int | None, bool]:
    """The catalogue's row estimate for a plain or materialised table, None when
    there is none (a view, another engine, a table never analysed); and whether
    TABLESAMPLE can read a share of the table's pages."""
    if conn.dialect.name in MYSQL:  # gap T57: InnoDB's estimate, NULL for a view
        query = sa.text("SELECT table_rows FROM information_schema.tables "
                        "WHERE table_schema = COALESCE(:schema, DATABASE()) "
                        "AND table_name = :name AND table_type = 'BASE TABLE'")
        value = conn.execute(query, {"schema": table.schema, "name": table.name}).scalar()
        return (None if value is None else int(value)), False
    if conn.dialect.name == "mssql":  # gap T62: the row count of the heap or clustered index
        name = conn.dialect.identifier_preparer.format_table(table)
        query = sa.text("SELECT SUM(p.rows) FROM sys.partitions p "
                        "WHERE p.object_id = OBJECT_ID(:name) AND p.index_id IN (0, 1)")
        value = conn.execute(query, {"name": name}).scalar()  # NULL for a view
        return (None if value is None else int(value)), False
    if conn.dialect.name == "oracle":  # gap T61: the optimizer's statistics, none for a view
        denormalize = conn.dialect.denormalize_name
        query = sa.text("SELECT num_rows FROM all_tables WHERE table_name = :name AND owner = "
                        "COALESCE(:schema, SYS_CONTEXT('USERENV', 'CURRENT_SCHEMA'))")
        value = conn.execute(query, {
            "schema": denormalize(table.schema) if table.schema else None,
            "name": denormalize(table.name)}).scalar()
        return (None if value is None else int(value)), False
    if conn.dialect.name == "hana":  # gap T104
        return _hana_estimate(conn, table)
    if conn.dialect.name != "postgresql":
        return None, False
    # The quoted name, as SQL would write it: to_regclass parses it, so a name
    # with quotes or dots is looked up, never executed.
    name = conn.dialect.identifier_preparer.format_table(table)
    query = sa.text("SELECT c.reltuples, c.relkind FROM pg_class c "
                    "WHERE c.oid = to_regclass(:name)")
    row = conn.execute(query, {"name": name}).first()
    if row is None or row[1] not in ("r", "m") or row[0] is None or row[0] < 0:
        return None, False
    return int(row[0]), True


def _replica_lag(conn: sa.Connection) -> float | None:
    """gap T142 (infra R10): how many seconds the data a replica has applied is behind its primary,
    None when the connection is not a replica. PostgreSQL: none behind once everything received is
    replayed while its WAL receiver is connected (an idle primary sends nothing, so a caught-up
    standby is 0, not its idle time; a receiver that lost its primary has replayed all it got and
    is behind all the same), else the time since the last transaction replayed; MySQL and
    MariaDB: Seconds_Behind_Source (_Master), the most behind of its channels. Replication that is
    stopped or has replayed nothing yet is lagging without end."""
    if conn.dialect.name == "postgresql":
        # a reader without pg_read_all_stats sees the receiver's row with its status NULL
        row = conn.execute(sa.text(
            "SELECT pg_is_in_recovery(), CASE WHEN pg_last_wal_receive_lsn() IS NOT NULL "
            "AND pg_last_wal_receive_lsn() = pg_last_wal_replay_lsn() AND EXISTS ("
            "SELECT 1 FROM pg_stat_wal_receiver WHERE status IS NULL OR status = 'streaming') "
            "THEN 0 ELSE EXTRACT(EPOCH FROM now() - pg_last_xact_replay_timestamp()) END")).first()
        if row is None or not row[0]:
            return None
        return math.inf if row[1] is None else max(0.0, float(row[1]))
    if conn.dialect.name in MYSQL:
        channels = conn.execute(sa.text("SHOW REPLICA STATUS")).mappings().all()
        if not channels:
            return None
        lags = [status.get("Seconds_Behind_Source", status.get("Seconds_Behind_Master"))
                for status in channels]
        return math.inf if any(value is None for value in lags) else max(float(v) for v in lags)
    raise SourceError("sql_replica_lag_unsupported")


def _data_bytes(conn: sa.Connection, table: sa.Table) -> int | None:
    """gap T139: the bytes a table's rows take by its catalogue, indexes left out: PostgreSQL's
    pg_table_size (TOAST included), MySQL's and MariaDB's data_length. None for a view, a
    partitioned parent and every other database (their figures need rights a reader rarely has)."""
    if conn.dialect.name in MYSQL:
        query = sa.text("SELECT data_length FROM information_schema.tables "
                        "WHERE table_schema = COALESCE(:schema, DATABASE()) "
                        "AND table_name = :name AND table_type = 'BASE TABLE'")
        value = conn.execute(query, {"schema": table.schema, "name": table.name}).scalar()
        return None if value is None else int(value)
    if conn.dialect.name != "postgresql":
        return None
    name = conn.dialect.identifier_preparer.format_table(table)  # looked up, never executed
    query = sa.text("SELECT pg_table_size(c.oid) FROM pg_class c "
                    "WHERE c.oid = to_regclass(:name) AND c.relkind IN ('r', 'm')")
    value = conn.execute(query, {"name": name}).scalar()
    return None if value is None else int(value)


def _hana_estimate(conn: sa.Connection, table: sa.Table) -> tuple[int | None, bool]:
    """gap T104: the record count HANA keeps for a table (summed over its partitions), and
    whether it is a column table, the only kind TABLESAMPLE reads. None for a view, or when
    the user may not read M_TABLES: the table is then counted exactly."""
    denormalize = conn.dialect.denormalize_name
    schema = table.schema or conn.dialect.default_schema_name  # sqlalchemy-hana: the user's
    if schema is None:
        return None, False
    query = sa.text("SELECT SUM(record_count), MIN(is_column_table) FROM sys.m_tables "
                    "WHERE schema_name = :schema AND table_name = :name")
    try:
        row = conn.execute(query, {"schema": denormalize(schema),
                                   "name": denormalize(table.name)}).first()
    except sa.exc.DBAPIError:  # a failed statement leaves a HANA transaction as it was
        return None, False
    if row is None or row[0] is None:
        return None, False
    return int(row[0]), row[1] == "TRUE"


def _text(value: object) -> str:
    if value is None:
        return ""
    if hasattr(value, "isoformat"):
        return str(value.isoformat())
    return str(value)


def rows_result(columns: list[tuple[str, str]], rows: list[tuple[Any, ...]], total: int,
                estimated: bool, whole: str, extra: dict[str, Any], *, mask: Callable[[str], str],
                retention_rules: list[Any], now_ms: int,
                record_identities: list[RecordIdentity | None] | None = None,
                ) -> tuple[list[Document], str, dict[str, Any]]:
    """(documents, coverage, extra metadata) for the rows read from one table: columns is
    each textual column's (name, declared type), in row order. Shared by every table
    connector (this one, connectors/db2i.py), so a table reads the same whatever holds it."""
    raw_header = [name for name, _ in columns]
    # Column names become finding paths, which are stored and shown: mask a
    # name that holds personal data, as locators are.
    header = [mask(name) for name in raw_header]
    nulls = sum(1 for row in rows for value in row if value is None)
    if retention_rules:
        from ..policy.retention_policy import column_counts

        extra["retention_rows"] = column_counts(retention_rules, raw_header, rows, now_ms)
    table_rows = [header] + [[_text(value) for value in row] for row in rows]
    documents = list(_batched(table_segments(table_rows, "sql",
                                             record_identities=record_identities), "sql", []))
    if estimated:  # never "full": the total is only an estimate
        coverage = f"sampled:{len(rows)}/~{total}"
    else:
        coverage = whole if len(rows) >= total else f"sampled:{len(rows)}/{total}"
    # gap T46: what the column classifier reads besides the findings; not stored.
    extra["column_profile"] = {
        masked: {"type": declared,
                 "non_null": sum(1 for row in rows if row[index] is not None),
                 "name_entities": name_candidates(name)}
        for index, (masked, (name, declared)) in enumerate(zip(header, columns))}
    return documents, coverage, {**extra, "rows_total": total, "rows_total_estimated": estimated,
                                 "rows_read": len(rows), "null_cells": nulls}


class SqlConnector:
    kind = "sql"
    resample = True  # never skipped as unchanged (gap O1)

    def __init__(self, url_secret: str, *, schemas: list[str] | None = None,
                 include: list[str] | None = None, exclude: list[str] | None = None,
                 mode: str = "sampled", sample_rows: int = 1000,
                 mask: Callable[[str], str] = lambda name: name,
                 max_replica_lag_seconds: int | None = None):
        self.url_secret = url_secret
        self.max_replica_lag_seconds = max_replica_lag_seconds  # gap T142
        self.schemas = schemas
        self.include = include or ["*"]
        self.exclude = exclude or []
        self.mode = mode
        self.sample_rows = sample_rows
        self.mask = mask
        self.stats = {"tables": 0, "binary_columns_skipped": 0}
        self.retention_rules: list[Any] = []  # set by the runner (retention_policy.py)
        self.now_ms = 0
        self._engine: sa.Engine | None = None
        self._tables: dict[str, sa.Table] = {}
        # Capability is selected once the SQLAlchemy dialect is resolved. TableParts can
        # inspect it before any row read, including for ordinary non-SAP SQL sources.
        self.sap_capabilities: SapCapabilities | None = None

    # --- connection ---------------------------------------------------------------
    def engine(self) -> sa.Engine:
        if self._engine is not None:
            return self._engine
        url = read_secret(self.url_secret, "sql_url_secret_unreadable")  # a file, or memory
        try:
            parsed = mysql_driver(sa.engine.make_url(url))
        except sa.exc.ArgumentError:
            raise SourceError("sql_url_invalid") from None
        connect_args = {}
        if parsed.get_backend_name() == "oracle":  # gap T61
            connect_args["dsn"] = oracle_dsn(parsed)
            parsed = parsed.difference_update_query(ORACLE_OPTIONS)
        elif parsed.get_backend_name() == "mssql":  # gap T62
            connect_args = mssql_args(parsed)
            parsed = parsed.difference_update_query(MSSQL_OPTIONS)
        elif parsed.get_backend_name() == "hana":  # gap T104
            parsed, connect_args = hana_args(parsed)
        elif parsed.get_backend_name() == "postgresql":
            # Startup options, not SET statements: a SET inside the first
            # transaction is undone when SQLAlchemy rolls that transaction back.
            connect_args["options"] = (f"-c default_transaction_read_only=on "
                                       f"-c statement_timeout={int(STATEMENT_TIMEOUT_MS)}")
        try:
            engine = sa.create_engine(parsed, poolclass=sa.pool.NullPool,
                                      connect_args=connect_args,
                                      hide_parameters=True)  # a key's values never in an error
        except (ImportError, sa.exc.NoSuchModuleError):
            raise SourceError("sql_driver_missing") from None
        dialect = engine.dialect.name
        if dialect == "hana":
            self.sap_capabilities = SAP_HANA_SQL
            self.stats.setdefault("provider_budget_wait_ms", 0)
            self.stats.setdefault("provider_budget_deferrals", 0)
            if parsed.host is None:  # hana_args validates this before engine creation
                raise SourceError("sql_url_invalid")
            budget_host = f"{parsed.host.lower()}:{parsed.port or 30015}"

            @sa.event.listens_for(engine, "before_cursor_execute")
            def _hana_request_budget(conn: sa.Connection, _cursor: Any, _statement: str,
                                     _parameters: Any, _context: Any, _many: bool) -> None:
                from . import budget

                active = budget.current()
                if active is None:
                    return
                try:
                    slot = conn.info.get("provider_slot")
                    if active.max_concurrent is not None and slot is None:
                        slot = active.acquire_slot(budget_host)
                        conn.info["provider_slot"] = slot
                    if slot is not None and slot.lost:
                        active.deferred_until = int(active.store.clock()) + 30_000
                        raise budget.Deferred(active.deferred_until)
                    budget.wait_turn(budget_host, time.sleep,
                                     on_wait=lambda seconds: self._add_budget_wait(seconds))
                except budget.Deferred:
                    self.stats["provider_budget_deferrals"] += 1
                    raise AssetReadError("throttled") from None

            @sa.event.listens_for(engine, "checkin")
            def _release_hana_slot(_dbapi_connection: Any, record: Any) -> None:
                slot = record.info.pop("provider_slot", None)
                if slot is not None:
                    slot.close()

        @sa.event.listens_for(engine, "connect")
        def _read_only(dbapi_connection: Any, _record: Any) -> None:
            cursor = dbapi_connection.cursor()
            try:
                if dialect == "sqlite":
                    cursor.execute("PRAGMA query_only = ON")
                elif dialect in MYSQL:  # gap T57: the session's, so a rollback keeps it
                    cursor.execute("SET SESSION TRANSACTION READ ONLY")
                    cursor.execute("SELECT VERSION()")
                    if "mariadb" in str(cursor.fetchone()[0]).lower():
                        cursor.execute("SET SESSION max_statement_time = "
                                       f"{STATEMENT_TIMEOUT_MS / 1000:g}")
                    else:
                        cursor.execute(f"SET SESSION max_execution_time = "
                                       f"{int(STATEMENT_TIMEOUT_MS)}")
                    dbapi_connection.commit()
                elif dialect == "oracle":  # gap T61: a limit on each round trip
                    dbapi_connection.call_timeout = STATEMENT_TIMEOUT_MS
            finally:
                cursor.close()

        if dialect == "mssql":
            # gap T62: SQL Server has no read-only session: nothing is ever committed, so a
            # transaction ends rolled back whatever ran in it
            @sa.event.listens_for(engine, "commit")
            def _never_commit(conn: sa.Connection) -> None:
                raise sa.exc.InvalidRequestError("the scanner never commits")

        if dialect in ("oracle", "hana"):
            # gap T61, T104: Oracle has no read-only session, only read-only transactions, so
            # each one starts read-only; SAP HANA's SET TRANSACTION is the same statement. The
            # DBAPI cursor, not the Connection: a statement on the Connection here would begin
            # another transaction.
            @sa.event.listens_for(engine, "begin")
            def _read_only_transaction(conn: sa.Connection) -> None:
                cursor = conn.connection.cursor()
                try:
                    cursor.execute("SET TRANSACTION READ ONLY")
                finally:
                    cursor.close()

        try:
            with engine.connect() as conn:
                conn.execute(sa.select(sa.literal_column("1")))  # FROM DUAL (DUMMY on HANA)
        except sa.exc.SQLAlchemyError:
            engine.dispose()
            raise SourceError("sql_connect_failed") from None  # message may hold the URL
        self._engine = engine
        return engine

    def _add_budget_wait(self, seconds: float) -> None:
        self.stats["provider_budget_wait_ms"] += max(0, int(round(seconds * 1000)))

    def close(self) -> None:
        if self._engine is not None:
            self._engine.dispose()
            self._engine = None

    # --- listing --------------------------------------------------------------------
    def _selected(self, qualified: str, table: str) -> bool:
        def matches(patterns: list[str]) -> bool:
            return any(fnmatch.fnmatch(qualified, p) or fnmatch.fnmatch(table, p) for p in patterns)

        return matches(self.include) and not matches(self.exclude)

    def list_assets(self) -> Iterator[AssetRef]:
        engine = self.engine()
        try:
            inspector = sa.inspect(engine)
            schemas: list[str | None] = [*self.schemas] if self.schemas else [None]
            found = []
            for schema in schemas:
                names = inspector.get_table_names(schema=schema) + inspector.get_view_names(schema=schema)
                for table in sorted(set(names)):
                    found.append((schema, table))
        except AssetReadError as exc:
            raise SourceError(exc.code) from None
        except sa.exc.SQLAlchemyError:
            raise SourceError("sql_catalog_unreadable") from None
        for schema, table in found:
            locator = f"{schema}.{table}" if schema else table
            if not self._selected(locator, table):
                continue
            self.stats["tables"] += 1
            yield AssetRef(locator=locator, filename=f"{table}.sqltable", digest=f"sql:{self.mode}",
                           metadata={"kind": "table", "schema": schema})

    def refs_for(self, locators: list[str]) -> list[AssetRef]:  # no change watch for databases
        raise SourceError("watch_not_supported")

    # --- reading ----------------------------------------------------------------
    def _table(self, ref: AssetRef) -> sa.Table:
        if ref.locator not in self._tables:
            schema = ref.metadata.get("schema")
            name = ref.locator[len(schema) + 1:] if schema else ref.locator
            try:
                with warnings.catch_warnings():
                    # "Did not recognize type ... of column <name>": a name can hold personal
                    # data (gap T57: MySQL's spatial types).
                    warnings.simplefilter("ignore", sa.exc.SAWarning)
                    self._tables[ref.locator] = sa.Table(name, sa.MetaData(), schema=schema,
                                                         autoload_with=self.engine())
            except sa.exc.SQLAlchemyError:
                raise AssetReadError("sql_table_unreadable") from None
        return self._tables[ref.locator]

    def replica_ready(self) -> None:
        """gap T142 (infra R10): with max_replica_lag_seconds set, wait until the replica is within
        it, asking every REPLICA_POLL_SECONDS for up to REPLICA_WAIT_SECONDS, then fail the table
        (sql_replica_lagging; the next run reads it). A connection that is not a replica, or whose
        lag cannot be read, stops the source: the job asked to read a replica, never the primary."""
        if self.max_replica_lag_seconds is None:
            return
        waited = 0
        while True:
            try:
                with self.engine().connect() as conn:
                    lag = _replica_lag(conn)
            except sa.exc.SQLAlchemyError:
                raise SourceError("sql_replica_status_unreadable") from None
            if lag is None:
                raise SourceError("sql_not_a_replica")
            if lag <= self.max_replica_lag_seconds:
                return
            if waited >= REPLICA_WAIT_SECONDS:
                raise AssetReadError("sql_replica_lagging")
            _sleep(REPLICA_POLL_SECONDS)
            waited += REPLICA_POLL_SECONDS

    def probe(self, ref: AssetRef) -> None:
        """Read one row (for `sources test`)."""
        table = self._table(ref)
        self.replica_ready()
        try:
            with self.engine().connect() as conn:
                conn.execute(sa.select(*table.columns).limit(1)).all()
        except sa.exc.SQLAlchemyError:
            raise AssetReadError("sql_read_failed") from None

    def catalogue(self, ref: AssetRef) -> dict[str, int | None]:
        """gap T139 (`sources estate`): one table's figures from the catalogue, no row read: the
        row estimate a sampled scan uses and the bytes its rows take; None where it has none."""
        table = self._table(ref)
        try:
            with self.engine().connect() as conn:
                return {"rows": _estimate(conn, table)[0], "bytes": _data_bytes(conn, table)}
        except sa.exc.SQLAlchemyError:
            raise AssetReadError("sql_catalog_unreadable") from None

    def read(self, ref: AssetRef) -> bytes:
        raise AssetReadError("sql_tables_are_read_as_rows")

    def scan(self, ref: AssetRef, *, checkpoint_state: tuple[tuple[str, ...], tuple[Any, ...], int]
             | None = None, checkpoint_key: Any = None, checkpoint_context: str | None = None,
             start_part: int = 0, previous_metadata: dict[str, Any] | None = None,
             record_fingerprinter: Callable[[list[tuple[str, Any]]], RecordIdentity] | None = None
             ) -> tuple["list[Document] | TableParts", str, dict[str, Any]]:
        """(documents, coverage, extra metadata) for one table; for a table read in parts
        (gap T115), its TableParts instead of the documents."""
        table = self._table(ref)
        binary = [c for c in table.columns if isinstance(c.type, (sa.types._Binary, sa.PickleType))]
        textual = [c for c in table.columns if c not in binary]
        self.stats["binary_columns_skipped"] += len(binary)
        extra = {"columns": len(table.columns),
                 "column_names": sorted(self.mask(c.name) for c in table.columns),
                 "binary_columns_skipped": sorted(self.mask(c.name) for c in binary)}
        identity_key = part_key(table) or []
        identity_columns = [column for column in identity_key if column in textual]
        identity_available = bool(identity_key and len(identity_columns) == len(identity_key)
                                   and record_fingerprinter is not None)
        extra["record_identity_available"] = identity_available

        if self.mode == "metadata_only":
            candidates = [{"column": self.mask(c.name), "entity": entity}
                          for c in table.columns for entity in name_candidates(c.name)]
            return [], "metadata_only", {**extra, "name_based_candidates": candidates}

        # Skipped binary columns mean the table was not wholly read.
        whole = "partial:binary_columns_skipped" if binary else "full"
        if not textual:
            return [], whole, {**extra, "rows_total": None}
        self.replica_ready()  # gap T142
        try:
            with self.engine().connect() as conn:
                estimate, pages = _estimate(conn, table) if self.mode == "sampled" else (None, False)
                estimated = estimate is not None and estimate > EXACT_COUNT_LIMIT
                total: int
                if estimate is not None and estimated:
                    total = estimate
                else:
                    total = conn.execute(sa.select(sa.func.count()).select_from(table)).scalar_one()
                to_read = total if self.mode == "full" else min(total, self.sample_rows)
                if to_read * len(textual) > MAX_CELLS:
                    key = part_key(table) if self.mode == "full" else None
                    if key is None:
                        # Refuse before reading: the rows would be held in memory.
                        raise ScanError("sql_table_too_large")
                    # gap T115: read in key ranges, each part committed on its own (jobs.py)
                    resumed_key: tuple[Any, ...] | None = None
                    resumed_part = 0
                    prior_binary: list[str] = []
                    if (conn.dialect.name == "hana" and checkpoint_state is not None
                            and checkpoint_key is not None and checkpoint_context is not None):
                        names, values, checkpoint_total = checkpoint_state
                        if (names == _key_signature(key)
                                and len(values) == len(key) and checkpoint_total == total):
                            resumed_key, resumed_part = values, start_part
                            prior_binary = list((previous_metadata or {}).get(
                                "binary_columns_skipped", []))
                    return TableParts(
                        self, table, textual, key, total, whole, extra,
                        checkpoint=resumed_key, checkpoint_key=checkpoint_key
                        if conn.dialect.name == "hana" else None,
                        checkpoint_context=checkpoint_context,
                        start_part=resumed_part, prior_binary_columns=prior_binary,
                        record_key=identity_key if identity_available else [],
                        record_fingerprinter=record_fingerprinter), whole, {}
                rows = self._rows(conn, table, textual, total, estimated, pages)
        except sa.exc.SQLAlchemyError:
            raise AssetReadError("sql_read_failed") from None

        # gap T57: a column of a type SQLAlchemy does not know (MySQL's spatial types) can
        # still hold bytes: it is skipped as a binary column is, never read as text.
        raw = {i for row in rows for i, value in enumerate(row)
               if isinstance(value, (bytes, bytearray, memoryview))}
        if raw:
            self.stats["binary_columns_skipped"] += len(raw)
            extra["binary_columns_skipped"] = sorted(
                self.mask(c.name) for c in [*binary, *(textual[i] for i in raw)])
            whole = "partial:binary_columns_skipped"
            keep = [i for i in range(len(textual)) if i not in raw]
            textual = [textual[i] for i in keep]
            rows = [tuple(row[i] for i in keep) for row in rows]
        columns = [(c.name, type(c.type).__name__.upper()) for c in textual]
        identities, missing = _sql_record_identities(textual, rows, identity_key,
                                                       record_fingerprinter if identity_available else None)
        extra["records_without_identity"] = missing
        return rows_result(columns, rows, total, estimated, whole, extra, mask=self.mask,
                           retention_rules=self.retention_rules, now_ms=self.now_ms,
                           record_identities=identities)

    def _random_rows(self, table: sa.Table, columns: list[Any], total: int, estimated: bool,
                     dialect: str, pages: bool) -> Any:
        """A query for up to sample_rows random rows of `columns`; `pages`: TABLESAMPLE can
        read this table."""
        if not estimated:
            return sa.select(*columns).order_by(_random(dialect)).limit(self.sample_rows)
        share = min(1.0, self.sample_rows * SAMPLE_OVERDRAW / max(total, 1))
        if not pages:
            # gap T57, T61, T62, T104: no TABLESAMPLE (or a HANA row table). Keep a share of the
            # rows as they are read, then sort only those: one pass over the table, no count(*)
            # and no sort of every row.
            return (sa.select(*columns).where(_random(dialect) < share)
                    .order_by(_random(dialect)).limit(self.sample_rows))
        # Large PostgreSQL or HANA column table: read a share of its pages instead of
        # sorting every row. The share is small, so a sort of what it returns is cheap.
        percent = 100.0 * share
        # gap T104: on HANA a number written into the SQL, as its grammar shows it; computed
        # here, never taken from input
        size: Any = sa.literal_column(f"{max(percent, 1e-6):.6f}") if dialect == "hana" else percent
        sample = sa.tablesample(table, sa.func.system(size))
        sampled = [sample.c[c.name] for c in columns]
        return sa.select(*sampled).order_by(_random(dialect)).limit(self.sample_rows)

    def _rows(self, conn: sa.Connection, table: sa.Table, textual: list[Any], total: int,
              estimated: bool = False, pages: bool = False,
              mode: str | None = None) -> list[tuple[Any, ...]]:
        if (mode or self.mode) == "full" or (not estimated and total <= self.sample_rows):
            return [tuple(r) for r in conn.execute(sa.select(*textual))]
        pk = list(table.primary_key.columns)
        dialect = conn.dialect.name
        if not pk:
            query = self._random_rows(table, textual, total, estimated, dialect, pages)
            return [tuple(r) for r in conn.execute(query)]
        # Newest by primary key, then random rows not already taken (gap O2).
        width = len(textual)
        newest_count = self.sample_rows // 2
        picked: dict[tuple[Any, ...], tuple[Any, ...]] = {}
        newest = sa.select(*textual, *pk).order_by(*[c.desc() for c in pk]).limit(newest_count)
        for row in conn.execute(newest):
            picked[tuple(row[width:])] = tuple(row[:width])
        extra = self._random_rows(table, [*textual, *pk], total, estimated, dialect, pages)
        for row in conn.execute(extra):
            if len(picked) >= self.sample_rows:
                break
            picked.setdefault(tuple(row[width:]), tuple(row[:width]))
        return list(picked.values())


def part_key(table: sa.Table) -> list[Any] | None:
    """gap T115: the columns a table is read in key ranges by: its primary key, else a unique
    key whose columns are all NOT NULL (a NULL is never greater than the last key read). A
    partial unique index (unique only WHERE ...) or one on expressions is no such key: its
    columns may repeat, and rows sharing a key across a part's end would be skipped."""
    if table.primary_key.columns:
        return list(table.primary_key.columns)
    unique = [list(c.columns) for c in table.constraints if isinstance(c, sa.UniqueConstraint)]
    unique += [list(i.columns) for i in table.indexes
               if i.unique and len(i.expressions) == len(i.columns)
               and not any(name.endswith("_where") and value is not None
                           for name, value in i.dialect_kwargs.items())]
    usable = [cols for cols in unique if cols and all(not c.nullable for c in cols)]
    return min(usable, key=lambda cols: (len(cols), [c.name for c in cols])) if usable else None


def _sql_record_identities(columns: list[Any], rows: list[tuple[Any, ...]], key: list[Any] | None,
                           fingerprinter: Callable[[list[tuple[str, Any]]], RecordIdentity]
                           | None) -> tuple[list[RecordIdentity | None], int]:
    """Create private identities only when every stable key column is present in the rows."""
    indexes = {column.name: index for index, column in enumerate(columns)}
    if not key or fingerprinter is None or any(column.name not in indexes for column in key):
        return [None] * len(rows), len(rows)
    identities: list[RecordIdentity | None] = []
    for row in rows:
        values = [(column.name, row[indexes[column.name]]) for column in key]
        identities.append(fingerprinter(values) if all(value is not None for _, value in values)
                          else None)
    return identities, sum(identity is None for identity in identities)


def after(key: list[Any], last: tuple[Any, ...]) -> Any:
    """Rows whose key comes after `last`, written out as OR terms (a > x OR (a = x AND b > y))
    rather than a row comparison, which SQL Server and Oracle do not take. A key of several
    columns adds the redundant a >= x, so the database reads a range of the key's index
    rather than the whole of it (gap T115)."""
    terms = sa.or_(*[sa.and_(*[key[j] == last[j] for j in range(i)], key[i] > last[i])
                     for i in range(len(key))])
    return terms if len(key) == 1 else sa.and_(key[0] >= last[0], terms)


@dataclass
class TableParts(Parts):
    """gap T115: a table too large for one read, read in key ranges. sample() is the sampled
    mode's read, for the column labels; iterating gives the parts in key order, each at most
    MAX_CELLS cells read in its own short transaction, so rows that change between parts may be
    missed or read twice (no snapshot; the user's choice). The last part is the first that
    returns fewer rows than a part holds (possibly none)."""
    connector: "SqlConnector"
    table: sa.Table
    textual: list[Any]
    key: list[Any]
    total: int
    whole: str
    extra: dict[str, Any]
    checkpoint: tuple[Any, ...] | None = None
    checkpoint_key: Any = None
    checkpoint_context: str | None = None
    start_part: int = 0
    prior_binary_columns: list[str] = field(default_factory=list)
    record_key: list[Any] = field(default_factory=list)
    record_fingerprinter: Callable[[list[tuple[str, Any]]], RecordIdentity] | None = None
    raw: set[str] = field(default_factory=set)  # columns found holding bytes, left out from then on
    counted = ("rows_read", "null_cells", "records_without_identity")  # sap R11: summed

    def __post_init__(self) -> None:
        self.appended = self.start_part > 0

    @property
    def size(self) -> int:
        """Rows a part holds: with its header row, at most PART_CELLS cells and never more than
        MAX_CELLS (table_segments)."""
        return max(1, min(PART_CELLS, MAX_CELLS) // len(self.textual) - 1)

    @property
    def expected(self) -> int:
        return max(1, -(-self.total // self.size))

    def coverage(self) -> str:
        """The table's coverage once every part is read."""
        if self.connector.sap_capabilities is SAP_HANA_SQL and not self.raw \
                and not self.prior_binary_columns:
            return "partial:hana_keyset_no_snapshot"
        return "partial:binary_columns_skipped" if self.raw or self.prior_binary_columns else self.whole

    def metadata(self) -> dict[str, Any]:
        """scan()'s extra metadata for the whole table, with the columns found holding bytes."""
        if not self.raw and not self.prior_binary_columns:
            return {**self.extra, **({"consistency": "best_effort"}
                                     if self.connector.sap_capabilities is SAP_HANA_SQL else {})}
        mask = self.connector.mask
        return {**self.extra, **({"consistency": "best_effort"}
                                  if self.connector.sap_capabilities is SAP_HANA_SQL else {}),
                "binary_columns_skipped": sorted(
            {*self.extra["binary_columns_skipped"], *self.prior_binary_columns,
             *(mask(name) for name in self.raw)})}

    def sample(self) -> tuple[list[Document], dict[str, Any]]:
        try:
            with self.connector.engine().connect() as conn:
                estimate, pages = _estimate(conn, self.table)
                estimated = estimate is not None and estimate > EXACT_COUNT_LIMIT
                rows = self.connector._rows(conn, self.table, self.textual,
                                            estimate if estimate is not None and estimated
                                            else self.total, estimated, pages, mode="sampled")
        except sa.exc.SQLAlchemyError:
            raise AssetReadError("sql_read_failed") from None
        columns, rows = self._text_only(rows)
        documents, _, extra = rows_result(columns, rows, self.total, False, self.whole, {},
                                          mask=self.connector.mask, retention_rules=[], now_ms=0)
        return documents, extra

    def __iter__(self) -> Iterator[Part]:
        from ..jobs.tasks import LedgerError, seal_keyset_checkpoint

        width, last, number = len(self.textual), self.checkpoint, self.start_part
        while True:
            number += 1
            query = sa.select(*self.textual, *self.key).order_by(*self.key).limit(self.size)
            if last is not None:
                query = query.where(after(self.key, last))
            self.connector.replica_ready()  # gap T142: before every part
            try:
                with self.connector.engine().connect() as conn:  # one short transaction a part
                    rows = [tuple(r) for r in conn.execute(query)]
            except sa.exc.SQLAlchemyError:
                raise AssetReadError("sql_read_failed") from None
            if rows:
                last = rows[-1][width:]
            columns, values = self._text_only([row[:width] for row in rows])
            identities, missing = _sql_record_identities(
                self.textual, [row[:width] for row in rows], self.record_key,
                self.record_fingerprinter)
            documents, _, extra = rows_result(
                columns, values, self.total, False, self.whole, {}, mask=self.connector.mask,
                retention_rules=self.connector.retention_rules, now_ms=self.connector.now_ms,
                record_identities=identities)
            extra["records_without_identity"] = missing
            extra.pop("column_profile", None)
            final = len(rows) < self.size
            if not final and last is not None and self.checkpoint_key is not None \
                    and self.checkpoint_context is not None:
                try:
                    extra["sql_checkpoint"] = seal_keyset_checkpoint(
                        self.checkpoint_key, self.checkpoint_context,
                        _key_signature(self.key), last, self.total)
                except LedgerError:
                    pass  # unsupported key value types replay from part one after interruption
            yield Part(number, documents, extra, final)
            if final:
                return

    def _text_only(self, rows: list[tuple[Any, ...]]
                   ) -> tuple[list[tuple[str, str]], list[tuple[Any, ...]]]:
        """As scan() does (gap T57): a column found holding bytes is left out, here from the part
        it is found in onwards, and the table is then not wholly read."""
        names = [c.name for c in self.textual]
        found = {names[i] for row in rows for i, value in enumerate(row)
                 if isinstance(value, (bytes, bytearray, memoryview))} - self.raw
        self.connector.stats["binary_columns_skipped"] += len(found)
        self.raw |= found
        keep = [i for i, name in enumerate(names) if name not in self.raw]
        columns = [(self.textual[i].name, type(self.textual[i].type).__name__.upper())
                   for i in keep]
        return columns, [tuple(row[i] for i in keep) for row in rows]


def _key_signature(key: list[Any]) -> tuple[str, ...]:
    """Schema identity for a keyset cursor, including SQL types so DDL changes replay safely."""
    return tuple(f"{column.name}:{type(column.type).__name__}:{column.type}" for column in key)
