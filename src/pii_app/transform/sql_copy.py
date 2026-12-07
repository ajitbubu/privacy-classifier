"""A transformed copy of a database's tables (gap T27a; engine plan R-POL-6, R-POL-7).

    privacy-scan transform --job job.yaml

The job's SQL source is read in full, through its own read-only connection, and never
written. Each table becomes a new table on a second connection, the job's
`transform.target_url_secret`, in `transform.target_schema`: every value detection finds is
replaced, inside its cell, by the job's style for its data type; every other cell is copied
as it is.

A table goes through the same steps as an uploaded CSV file: its rows are written as CSV
text, scanned by the scan pipeline, redacted by the CSV writer (which checks each mask's
position) and scanned again (redact.rescan). A table that fails any step is not written.

Rules:
- A target table that exists is never overwritten or added to, unless this job wrote it
  (gap T27b): the target's REGISTRY table names each copy and the job that wrote it. Such a
  table is dropped and written again in one transaction, so a reader sees the old copy or
  the new one, never neither. Any other existing table is refused.
- A copy of a table the source no longer lists (deleted, renamed, no longer selected) is
  dropped with its registry row after the run (gap T52e); only this job's copies. Nothing is
  dropped in a run where the source lists no table, or where one of the job's schemas holds
  no table or view at all (a mistyped or dropped schema, or, on a database whose catalogue
  shows only what the connection may read, one it lost the right to): those copies are kept
  and counted (tables_kept_unlisted). A drop that fails is counted (drop_failures): the run
  keeps the tables it wrote and is reported partial, not failed (/review of PR #8, #10).
- The REGISTRY table is trusted: anyone who can write it can make the job replace or drop a
  table it names. Give the target connection rights in the target schema only.
- Source and target must not be the same schema of the same database. On MySQL and MariaDB
  a schema is a database (gap T57): `target_schema` names the target database, and a target
  on the source's server is refused when it is a database the source reads, whatever the
  URLs' database names.
- Views are not copied. Binary columns cannot be scanned: they are created in the copy and
  left empty (NULL), and the summary counts them.
- A column with a transformed cell whose type is not text (a number, a date) becomes text
  in the copy; the summary counts those columns.
- Columns are created with their names and types only: no keys, indexes or constraints.
- Column names that held personal data are the masked names (as in a redacted CSV header).
- Each table is written in one transaction, so a failure leaves no half table.
- Only counts and fixed codes are printed or raised, never values or names.
"""

import csv
import io
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

import sqlalchemy as sa

from ..audit.keys import load_pseudonym_key
from ..connectors.base import AssetReadError, SourceError
from ..connectors.sql import (
    EXACT_COUNT_LIMIT,
    MYSQL,
    STATEMENT_TIMEOUT_MS,
    SqlConnector,
    _text,
    mysql_driver,
)
from ..extract.core import MAX_CELLS, csv_dialect, extract_documents
from ..pipeline import Pipeline
from ..policy.catalog import is_data_type
from ..schema import ScanError
from ..store.store import canonical_position
from .redact import (
    KEYED_STYLES,
    STYLES,
    VAULT_STYLES,
    RedactionError,
    merge_spans,
    redact_csv,
    rescan,
)

INSERT_BATCH = 500
# gap T27b: which tables of the target each job wrote, so a later run may replace them.
REGISTRY = "privacy_scan_copies"
_FILENAME = "table.csv"


class TransformError(Exception):
    """A fixed code; never a value, a name or a URL."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def check_styles(config: Any) -> None:
    """The job's styles are known, and its data types too (gap T27a)."""
    if config.style not in STYLES or not set(config.styles.values()) <= set(STYLES):
        raise TransformError("unknown_style")
    # gap T26c (design decision 7): scheduled copies would add vault rows on every run.
    if config.style in VAULT_STYLES or set(config.styles.values()) & set(VAULT_STYLES):
        raise TransformError("tokenize_not_for_sql_copies")
    if not all(is_data_type(entity) for entity in [*config.styles, *(config.data_types or [])]):
        raise TransformError("unknown_data_type")


def _target_engine(secret: str) -> sa.Engine:
    try:
        url = mysql_driver(sa.engine.make_url(Path(secret).read_text(encoding="utf-8").strip()))
    except OSError:
        raise TransformError("target_url_secret_unreadable") from None
    except sa.exc.ArgumentError:
        raise TransformError("target_url_invalid") from None
    if url.get_backend_name() in ("oracle", "mssql", "hana"):
        # gap T61, T62, T104: Oracle, SQL Server and SAP HANA are sources only; writing to them
        # is not built or tested, and their TLS options need the connector's own handling
        # (connectors/sql.py).
        raise TransformError("target_engine_unsupported")
    connect_args = {}
    if url.get_backend_name() == "postgresql":
        connect_args["options"] = f"-c statement_timeout={int(STATEMENT_TIMEOUT_MS)}"
    try:
        engine = sa.create_engine(url, poolclass=sa.pool.NullPool, connect_args=connect_args,
                                  hide_parameters=True)  # copied values never in an error
        with engine.connect() as conn:
            conn.execute(sa.text("SELECT 1"))
    except (ImportError, sa.exc.NoSuchModuleError):
        raise TransformError("target_driver_missing") from None
    except sa.exc.SQLAlchemyError:
        raise TransformError("target_connect_failed") from None  # message may hold the URL
    return engine


def _same_place(source: sa.Engine, target: sa.Engine, schemas: list[str] | None,
                target_schema: str | None) -> bool:
    """Would the copy land in a schema the source reads?"""
    a, b = source.url, target.url
    # gap T57: on MySQL and MariaDB a schema is a database, so the same server is the same
    # place whatever database each URL names, and whether it is named mysql:// or mariadb://.
    def backend(url: sa.engine.URL) -> str:
        return "mysql" if url.get_backend_name() in MYSQL else url.get_backend_name()

    same_db = (backend(a) == backend(b) and a.host == b.host
               and (a.port or None) == (b.port or None)
               and (a.database == b.database or source.dialect.name in MYSQL))
    if not same_db:
        return False
    default = sa.inspect(source).default_schema_name
    read: set[str | None] = set(schemas) if schemas else {default}
    return (target_schema or sa.inspect(target).default_schema_name) in read


def _rows(engine: sa.Engine, table: sa.Table) -> list[tuple[Any, ...]]:
    try:
        with engine.connect() as conn:
            total = conn.execute(sa.select(sa.func.count()).select_from(table)).scalar_one()
            if total > EXACT_COUNT_LIMIT or total * max(len(table.columns), 1) > MAX_CELLS:
                raise TransformError("sql_table_too_large")  # the rows are held in memory
            return [tuple(row) for row in conn.execute(sa.select(*table.columns))]
    except sa.exc.SQLAlchemyError:
        raise TransformError("sql_read_failed") from None


def _csv(rows: list[list[str]]) -> bytes:
    out = io.StringIO()
    csv.writer(out, lineterminator="\r\n").writerows(rows)
    return out.getvalue().encode("utf-8")


def _parse(data: bytes) -> list[list[str]]:
    text = data.decode("utf-8")
    return list(csv.reader(io.StringIO(text, newline=""), csv_dialect(text)))


def _plan(config: Any, policy: Any = None) -> Callable[[str], tuple[str | None, dict[str, Any]]]:
    """entity -> (style, options) for each finding; style None keeps the value (gap T44)."""
    if policy is not None:
        def by_policy(entity: str) -> tuple[str | None, dict[str, Any]]:
            action = policy.resolve(entity, "sql", config.jurisdiction)
            return action.style, action.options
        return by_policy
    return lambda entity: (config.styles.get(entity, config.style), config.style_options)


def transform_table(table: sa.Table, rows: list[tuple[Any, ...]], pipeline: Pipeline, config: Any,
                    key: bytes, policy: Any = None
                    ) -> tuple[list[str], list[tuple[Any, ...]], dict[str, Any]]:
    """(column names, rows, counts) of the copy of one table, in memory. Refuses with a
    TransformError, or a RedactionError's code, before anything is written."""
    binary = {index for index, column in enumerate(table.columns)
              if isinstance(column.type, (sa.types._Binary, sa.PickleType))}
    textual = [index for index in range(len(table.columns)) if index not in binary]
    header = [table.columns[index].name for index in textual]
    text_rows = [header] + [[_text(row[index]) for index in textual] for row in rows]
    try:
        data = _csv(text_rows)
        # The writer and extraction read the CSV with the dialect they detect; it must
        # read back as these exact cells, or positions would not mean the same cells.
        if _parse(data) != text_rows:
            raise TransformError("table_not_representable_as_csv")
    except (csv.Error, UnicodeError):
        raise TransformError("table_not_representable_as_csv") from None

    wanted = set(config.data_types) if config.data_types else None
    plan = _plan(config, policy)
    items: list[dict[str, Any]] = []
    entities: Counter[str] = Counter()
    allowed = 0
    for document in extract_documents(data, _FILENAME, ocr=False):
        for finding in pipeline.scan_document(document):
            if wanted is not None and finding.entity not in wanted:
                continue
            style, options = plan(finding.entity)
            if style is None:  # gap T44: the policy says allow
                allowed += 1
                continue
            locus, start, end = canonical_position(finding.anchor.path, finding.start, finding.end)
            items.append({"locus": locus, "locus_start": start, "locus_end": end,
                          "entity": finding.entity, "decision": "redact",
                          "style": style, "options": options})
            entities[finding.entity] += 1
    spans = merge_spans(items, key)
    redacted = redact_csv(data, spans)
    rescan(redacted, extract_documents(redacted.data, _FILENAME, ocr=False),
           pipeline.scan_document)
    out = _parse(redacted.data)
    if len(out) != len(text_rows) or any(len(a) != len(b) for a, b in zip(out, text_rows)):
        raise TransformError("table_shape_changed")

    names = list(header)
    for position, index in enumerate(textual):
        names[position] = out[0][position]
    if len(set(names)) != len(names):
        raise TransformError("masked_column_names_collide")
    changed_columns: set[int] = set()
    copy = []
    for row, before, after in zip(rows, text_rows[1:], out[1:]):
        values = [None if index in binary else row[index] for index in range(len(table.columns))]
        for position, index in enumerate(textual):
            if after[position] != before[position]:
                values[index] = after[position]
                changed_columns.add(index)
        copy.append(tuple(values))
    all_names = []
    textual_names = iter(names)
    for index, column in enumerate(table.columns):
        all_names.append(column.name if index in binary else next(textual_names))
    as_text = {index for index in changed_columns
               if not isinstance(table.columns[index].type, sa.String)}
    counts = {"entities": entities, "columns_as_text": as_text, "binary": binary,
              "allowed": allowed,
              "cells_transformed": sum(1 for a, b in zip(out[1:], text_rows[1:])
                                       for x, y in zip(a, b) if x != y)}
    return all_names, copy, counts


def _registry(schema: str | None) -> sa.Table:
    return sa.Table(REGISTRY, sa.MetaData(),
                    sa.Column("table_name", sa.String(255), primary_key=True),
                    sa.Column("job", sa.String(100), nullable=False),
                    sa.Column("written_ms", sa.BigInteger, nullable=False), schema=schema)


def _write(target: sa.Engine, schema: str | None, name: str, table: sa.Table,
           names: list[str], rows: list[tuple[Any, ...]], counts: dict[str, Any], job_name: str) -> str:
    """Write one copy; returns "written" or "replaced"."""
    if name == REGISTRY:
        raise TransformError("target_table_exists")
    columns = []
    for index, (column, new_name) in enumerate(zip(table.columns, names)):
        kind = sa.Text() if index in counts["columns_as_text"] else column.type
        columns.append(sa.Column(new_name, kind, nullable=True))
    registry = _registry(schema)
    try:
        with target.begin() as conn:
            registry.create(conn, checkfirst=True)
            outcome = "written"
            if sa.inspect(conn).has_table(name, schema=schema):
                owner = conn.execute(sa.select(registry.c.job)
                                     .where(registry.c.table_name == name)).scalar()
                if owner != job_name:  # someone else's table, or another job's copy
                    raise TransformError("target_table_exists")
                sa.Table(name, sa.MetaData(), schema=schema).drop(conn)
                outcome = "replaced"
            copy = sa.Table(name, sa.MetaData(), *columns, schema=schema)
            copy.create(conn)
            conn.execute(registry.delete().where(registry.c.table_name == name))
            conn.execute(registry.insert().values(table_name=name, job=job_name,
                                                  written_ms=int(time.time() * 1000)))
            keys = [column.name for column in columns]
            for start in range(0, len(rows), INSERT_BATCH):
                conn.execute(copy.insert(), [dict(zip(keys, row))
                                             for row in rows[start:start + INSERT_BATCH]])
    except sa.exc.SQLAlchemyError:
        raise TransformError("target_write_failed") from None
    return outcome


def _drop_orphans(target: sa.Engine, schema: str | None, listed: set[str], job_name: str,
                  drop: bool) -> Counter[str]:
    """gap T52e: drop this job's copies of tables the source no longer lists (deleted, renamed
    or no longer selected), with their registry rows. Only tables the registry names as this
    job's; a table listed but refused this run keeps its last copy. With drop False (the
    source or one of its schemas listed nothing) they are only counted. Never raises: the
    run's tables are written by now (/review of PR #8). Counts tables_dropped,
    tables_kept_unlisted and drop_failures."""
    registry = _registry(schema)
    counts: Counter[str] = Counter()
    try:
        with target.connect() as conn:
            if not sa.inspect(conn).has_table(REGISTRY, schema=schema):
                return counts
            owned: list[str] = list(conn.execute(sa.select(registry.c.table_name)
                                      .where(registry.c.job == job_name)).scalars())
    except sa.exc.SQLAlchemyError:
        counts["drop_failures"] += 1
        return counts
    for name in sorted(set(owned) - listed):
        if not drop:
            counts["tables_kept_unlisted"] += 1
            continue
        try:
            with target.begin() as conn:  # one table at a time: the rest stay as they are
                if sa.inspect(conn).has_table(name, schema=schema):
                    sa.Table(name, sa.MetaData(), schema=schema).drop(conn)
                conn.execute(registry.delete().where(registry.c.table_name == name)
                             .where(registry.c.job == job_name))
        except sa.exc.SQLAlchemyError:
            counts["drop_failures"] += 1
            continue
        counts["tables_dropped"] += 1
    return counts


def transform_job(job: Any, pipeline: Pipeline, settings: Any) -> dict[str, Any]:
    """Copy every table of the job's SQL source; returns counts only."""
    config = job.transform
    if job.source.kind != "sql" or config is None:
        raise TransformError("transform_needs_a_sql_source")
    key = load_pseudonym_key(settings.pseudonym_key_file)
    policy = None
    if config.policy:  # gap T44
        from ..policy.engine import PolicyError, load_policy

        try:
            policy = load_policy(config.policy)
        except PolicyError as exc:
            raise TransformError(exc.code) from None
        if config.data_types and not all(is_data_type(e) for e in config.data_types):
            raise TransformError("unknown_data_type")
        actions = policy.reachable("sql", config.jurisdiction)
        if "tokenize" in actions:  # gap T26c design decision 7
            raise TransformError("tokenize_not_for_sql_copies")
        if not key and actions & set(KEYED_STYLES):
            raise TransformError("pseudonym_key_not_configured")
    else:
        check_styles(config)
        if not key and (config.style in KEYED_STYLES
                        or set(config.styles.values()) & set(KEYED_STYLES)):
            raise TransformError("pseudonym_key_not_configured")

    source = job.source
    connector = SqlConnector(source.url_secret, schemas=source.schemas, include=source.include,
                             exclude=source.exclude, mode="full")
    try:
        try:
            engine = connector.engine()  # read-only (connectors/sql.py)
        except SourceError as exc:
            raise TransformError(exc.code) from None
        target = _target_engine(config.target_url_secret)
        try:
            # The schema the copy is written in, before the check: the check must look where
            # the copy will land (gap T57; on SQLite target_schema is not used).
            schema = (config.target_schema
                      if target.dialect.name in ("postgresql", *MYSQL) else None)
            if _same_place(engine, target, source.schemas, schema):
                raise TransformError("target_is_the_source")
            if schema:
                try:
                    with target.begin() as conn:
                        conn.execute(sa.schema.CreateSchema(schema, if_not_exists=True))
                except sa.exc.SQLAlchemyError:
                    raise TransformError("target_schema_not_created") from None
            try:
                inspector = sa.inspect(engine)
                views = {(ref_schema, view) for ref_schema in (source.schemas or [None])
                         for view in inspector.get_view_names(schema=ref_schema)}
                # Before include/exclude: a schema with nothing at all in it may be mistyped or
                # dropped, or (where the catalogue shows only what the connection may read)
                # one it lost the right to, not one emptied on purpose. PostgreSQL's catalogue
                # lists tables whatever the rights; there a lost right is a read refusal.
                empty_schema = any(not inspector.get_table_names(schema=ref_schema)
                                   and not inspector.get_view_names(schema=ref_schema)
                                   for ref_schema in (source.schemas or []))
                refs = list(connector.list_assets())
            except (SourceError, sa.exc.SQLAlchemyError):
                raise TransformError("sql_catalog_unreadable") from None
            totals: Counter[str] = Counter()  # tables_written, rows_written, ...
            refused: Counter[str] = Counter()
            entities: Counter[str] = Counter()
            for ref in refs:
                ref_schema = ref.metadata.get("schema")
                name = ref.locator[len(ref_schema) + 1:] if ref_schema else ref.locator
                if (ref_schema, name) in views:
                    totals["views_skipped"] += 1
                    continue
                try:
                    table = connector._table(ref)
                    rows = _rows(engine, table)
                    names, copy, counts = transform_table(table, rows, pipeline, config,
                                                          key or b"", policy)
                    outcome = _write(target, schema, name, table, names, copy, counts, job.name)
                except TransformError as exc:
                    refused[exc.code] += 1
                    continue
                except (RedactionError, ScanError, AssetReadError) as exc:
                    refused[exc.code] += 1
                    continue
                except Exception:  # never a message: it can hold values
                    refused["sql_read_failed"] += 1
                    continue
                totals["tables_written"] += 1
                totals["tables_replaced"] += outcome == "replaced"
                totals["rows_written"] += len(copy)
                totals["cells_transformed"] += counts["cells_transformed"]
                totals["findings_allowed"] += counts["allowed"]
                entities.update(counts["entities"])
                totals["columns_as_text"] += len(counts["columns_as_text"])
                totals["binary_columns_emptied"] += len(counts["binary"])
            listed = {ref.locator[len(s) + 1:] if (s := ref.metadata.get("schema")) else ref.locator
                      for ref in refs}
            totals.update(_drop_orphans(target, schema, listed, job.name,
                                        drop=bool(listed) and not empty_schema))
        finally:
            target.dispose()
    finally:
        connector.close()
    return {**{name: totals[name] for name in ('tables_written', 'tables_replaced', 'views_skipped', 'tables_dropped', 'tables_kept_unlisted', 'drop_failures', 'rows_written', 'cells_transformed', 'findings_allowed', 'columns_as_text', 'binary_columns_emptied')},
            "tables_refused": dict(refused), "entities": dict(sorted(entities.items()))}
