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
                     statistics) and random rows a DBMS_RANDOM filter keeps.
  full               every row (still split into documents of MAX_CHARS).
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
  start) and statements time out on PostgreSQL, MySQL (max_execution_time,
  reads only), MariaDB (max_statement_time) and Oracle (python-oracledb's
  call_timeout, each round trip).
- Binary columns (BLOB, BYTEA, VARBINARY...) are skipped and listed.
- The connection URL holds a password, so it is read from a secret file and
  never logged; errors carry fixed codes only.
- Only drivers that are installed work: SQLite (built in), PostgreSQL (the
  `postgres` extra) and MySQL or MariaDB through PyMySQL (the `mysql` extra,
  gap T57; a mysql:// or mariadb:// URL with no driver named uses it, never
  the GPL mysqlclient) and Oracle through python-oracledb in thin mode (the
  `oracle` extra, gap T61; no Oracle Client libraries). A SQL Server driver
  is not bundled; such a URL fails with sql_driver_missing.
- Oracle's TLS (gap T61): SQLAlchemy builds its own connect descriptor with
  PROTOCOL=TCP and drops a `protocol` option, so the descriptor is built here,
  from the URL's host, port and service name (or SID) with `protocol=tcps` and
  `ssl_server_dn_match` honoured. A URL with neither a service name nor a SID
  (a TNS alias) is refused: its encryption could not be known.
"""

import fnmatch
import re
import warnings
from collections.abc import Callable, Iterator
from typing import Any

import sqlalchemy as sa

from ..extract.core import MAX_CELLS, _batched, table_segments
from ..schema import Document, ScanError
from .base import AssetReadError, AssetRef, SourceError, read_secret

STATEMENT_TIMEOUT_MS = 60_000
EXACT_COUNT_LIMIT = 1_000_000  # above this estimate, no count(*), no sort
MYSQL = ("mysql", "mariadb")  # SQLAlchemy's dialect names for MySQL and MariaDB (gap T57)
ORACLE_OPTIONS = ("protocol", "ssl_server_dn_match")  # read here, never passed on (gap T61)
SAMPLE_OVERDRAW = 3  # TABLESAMPLE picks pages, not rows: ask for more than needed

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
    if dialect == "mssql":
        return sa.func.newid()
    if dialect == "oracle":
        return sa.literal_column("dbms_random.value")
    return sa.func.random()  # sqlite, postgresql


def mysql_driver(url: sa.engine.URL) -> sa.engine.URL:
    """gap T57: a mysql:// or mariadb:// URL with no driver named uses PyMySQL (MIT), not
    SQLAlchemy's default, mysqlclient (GPL). gap T61: oracle:// uses python-oracledb."""
    if url.drivername in MYSQL:
        return url.set(drivername=f"{url.drivername}+pymysql")
    if url.drivername == "oracle":
        return url.set(drivername="oracle+oracledb")
    return url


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


def _estimate(conn: sa.Connection, table: sa.Table) -> int | None:
    """The catalogue's row estimate for a plain or materialised table; None when
    there is none (a view, another engine, a table never analysed)."""
    if conn.dialect.name in MYSQL:  # gap T57: InnoDB's estimate, NULL for a view
        query = sa.text("SELECT table_rows FROM information_schema.tables "
                        "WHERE table_schema = COALESCE(:schema, DATABASE()) "
                        "AND table_name = :name AND table_type = 'BASE TABLE'")
        value = conn.execute(query, {"schema": table.schema, "name": table.name}).scalar()
        return None if value is None else int(value)
    if conn.dialect.name == "oracle":  # gap T61: the optimizer's statistics, none for a view
        denormalize = conn.dialect.denormalize_name
        query = sa.text("SELECT num_rows FROM all_tables WHERE table_name = :name AND owner = "
                        "COALESCE(:schema, SYS_CONTEXT('USERENV', 'CURRENT_SCHEMA'))")
        value = conn.execute(query, {
            "schema": denormalize(table.schema) if table.schema else None,
            "name": denormalize(table.name)}).scalar()
        return None if value is None else int(value)
    if conn.dialect.name != "postgresql":
        return None
    # The quoted name, as SQL would write it: to_regclass parses it, so a name
    # with quotes or dots is looked up, never executed.
    name = conn.dialect.identifier_preparer.format_table(table)
    query = sa.text("SELECT c.reltuples, c.relkind FROM pg_class c "
                    "WHERE c.oid = to_regclass(:name)")
    row = conn.execute(query, {"name": name}).first()
    if row is None or row[1] not in ("r", "m") or row[0] is None or row[0] < 0:
        return None
    return int(row[0])


def _text(value: object) -> str:
    if value is None:
        return ""
    if hasattr(value, "isoformat"):
        return str(value.isoformat())
    return str(value)


def rows_result(columns: list[tuple[str, str]], rows: list[tuple[Any, ...]], total: int,
                estimated: bool, whole: str, extra: dict[str, Any], *, mask: Callable[[str], str],
                retention_rules: list[Any], now_ms: int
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
    documents = list(_batched(table_segments(table_rows, "sql"), "sql", []))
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
                 mask: Callable[[str], str] = lambda name: name):
        self.url_secret = url_secret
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
        elif parsed.get_backend_name() == "postgresql":
            # Startup options, not SET statements: a SET inside the first
            # transaction is undone when SQLAlchemy rolls that transaction back.
            connect_args["options"] = (f"-c default_transaction_read_only=on "
                                       f"-c statement_timeout={int(STATEMENT_TIMEOUT_MS)}")
        try:
            engine = sa.create_engine(parsed, poolclass=sa.pool.NullPool,
                                      connect_args=connect_args)
        except (ImportError, sa.exc.NoSuchModuleError):
            raise SourceError("sql_driver_missing") from None
        dialect = engine.dialect.name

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

        if dialect == "oracle":
            # gap T61: Oracle has no read-only session, only read-only transactions, so
            # each one starts read-only. The DBAPI cursor, not the Connection: a statement
            # on the Connection here would begin another transaction.
            @sa.event.listens_for(engine, "begin")
            def _read_only_transaction(conn: sa.Connection) -> None:
                cursor = conn.connection.cursor()
                try:
                    cursor.execute("SET TRANSACTION READ ONLY")
                finally:
                    cursor.close()

        try:
            with engine.connect() as conn:
                conn.execute(sa.select(sa.literal_column("1")))  # FROM DUAL on Oracle
        except sa.exc.SQLAlchemyError:
            engine.dispose()
            raise SourceError("sql_connect_failed") from None  # message may hold the URL
        self._engine = engine
        return engine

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

    def probe(self, ref: AssetRef) -> None:
        """Read one row (for `sources test`)."""
        table = self._table(ref)
        try:
            with self.engine().connect() as conn:
                conn.execute(sa.select(*table.columns).limit(1)).all()
        except sa.exc.SQLAlchemyError:
            raise AssetReadError("sql_read_failed") from None

    def read(self, ref: AssetRef) -> bytes:
        raise AssetReadError("sql_tables_are_read_as_rows")

    def scan(self, ref: AssetRef) -> tuple[list[Document], str, dict[str, Any]]:
        """(documents, coverage, extra metadata) for one table."""
        table = self._table(ref)
        binary = [c for c in table.columns if isinstance(c.type, (sa.types._Binary, sa.PickleType))]
        textual = [c for c in table.columns if c not in binary]
        self.stats["binary_columns_skipped"] += len(binary)
        extra = {"columns": len(table.columns),
                 "column_names": sorted(self.mask(c.name) for c in table.columns),
                 "binary_columns_skipped": sorted(self.mask(c.name) for c in binary)}

        if self.mode == "metadata_only":
            candidates = [{"column": self.mask(c.name), "entity": entity}
                          for c in table.columns for entity in name_candidates(c.name)]
            return [], "metadata_only", {**extra, "name_based_candidates": candidates}

        # Skipped binary columns mean the table was not wholly read.
        whole = "partial:binary_columns_skipped" if binary else "full"
        if not textual:
            return [], whole, {**extra, "rows_total": None}
        try:
            with self.engine().connect() as conn:
                estimate = _estimate(conn, table) if self.mode == "sampled" else None
                estimated = estimate is not None and estimate > EXACT_COUNT_LIMIT
                total: int
                if estimate is not None and estimated:
                    total = estimate
                else:
                    total = conn.execute(sa.select(sa.func.count()).select_from(table)).scalar_one()
                to_read = total if self.mode == "full" else min(total, self.sample_rows)
                if to_read * len(textual) > MAX_CELLS:
                    # Refuse before reading: the rows would be held in memory.
                    raise ScanError("sql_table_too_large")
                rows = self._rows(conn, table, textual, total, estimated)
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
        return rows_result(columns, rows, total, estimated, whole, extra, mask=self.mask,
                           retention_rules=self.retention_rules, now_ms=self.now_ms)

    def _random_rows(self, table: sa.Table, columns: list[Any], total: int, estimated: bool,
                     dialect: str) -> Any:
        """A query for up to sample_rows random rows of `columns`."""
        if not estimated:
            return sa.select(*columns).order_by(_random(dialect)).limit(self.sample_rows)
        share = min(1.0, self.sample_rows * SAMPLE_OVERDRAW / max(total, 1))
        if dialect in MYSQL or dialect == "oracle":
            # gap T57, T61: no TABLESAMPLE. Keep a share of the rows as they are read, then
            # sort only those: one pass over the table, no count(*) and no sort of every row.
            return (sa.select(*columns).where(_random(dialect) < share)
                    .order_by(_random(dialect)).limit(self.sample_rows))
        # Large PostgreSQL table: read a share of its pages instead of sorting
        # every row. The share is small, so a sort of what it returns is cheap.
        percent = 100.0 * share
        sample = sa.tablesample(table, sa.func.system(percent))
        sampled = [sample.c[c.name] for c in columns]
        return sa.select(*sampled).order_by(_random(dialect)).limit(self.sample_rows)

    def _rows(self, conn: sa.Connection, table: sa.Table, textual: list[Any], total: int,
              estimated: bool = False) -> list[tuple[Any, ...]]:
        if self.mode == "full" or (not estimated and total <= self.sample_rows):
            return [tuple(r) for r in conn.execute(sa.select(*textual))]
        pk = list(table.primary_key.columns)
        dialect = conn.dialect.name
        if not pk:
            query = self._random_rows(table, textual, total, estimated, dialect)
            return [tuple(r) for r in conn.execute(query)]
        # Newest by primary key, then random rows not already taken (gap O2).
        width = len(textual)
        newest_count = self.sample_rows // 2
        picked: dict[tuple[Any, ...], tuple[Any, ...]] = {}
        newest = sa.select(*textual, *pk).order_by(*[c.desc() for c in pk]).limit(newest_count)
        for row in conn.execute(newest):
            picked[tuple(row[width:])] = tuple(row[:width])
        extra = self._random_rows(table, [*textual, *pk], total, estimated, dialect)
        for row in conn.execute(extra):
            if len(picked) >= self.sample_rows:
                break
            picked.setdefault(tuple(row[width:]), tuple(row[:width]))
        return list(picked.values())
