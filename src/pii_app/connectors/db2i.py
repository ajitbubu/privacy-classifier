"""DB2 for i connector (gap T53): the tables of an IBM i system (formerly AS/400), read
through JTOpen, IBM's open-source JDBC driver (IBM Public License 1.0), called with JPype1
(the `ibmi` extra). IBM's ODBC driver is not used: it carries IBM's licence.

What a table gives is what connectors/sql.py gives (rows_result): one asset per table or
view, modes sampled | full | metadata_only, the newest rows by primary key plus random rows,
binary columns skipped and listed, masked column names, the column classifier's profile
(gap T46) and schema drift. IBM i calls a schema a library; a job names its libraries.

Safety:
- The connection is read-only (JTOpen `access=read only`), uses TLS unless the job turns it
  off, and every statement times out (STATEMENT_TIMEOUT_MS, as for PostgreSQL).
- Names come from the catalogue (JDBC DatabaseMetaData) and are quoted; the job's text never
  becomes SQL. Catalogue patterns treat "_" as a wildcard, so every row is checked for the
  exact library and table.
- The password is read from a secret file. Errors carry fixed codes only: a Java exception's
  message can hold the host, the user or a value, so it is never kept.
- Scanning never downloads: the JTOpen jar is a file on disk (the job's driver_jar; the image
  puts it at DEFAULT_JAR when built with the `ibmi` extra) and needs a Java runtime.

Not tested against a real IBM i system: the tests use a JDBC-shaped fake.
"""

import fnmatch
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from ..extract.core import MAX_CELLS
from ..schema import Document, ScanError
from .base import AssetReadError, AssetRef, SourceError, read_secret
from .sql import STATEMENT_TIMEOUT_MS, name_candidates, rows_result

DRIVER_CLASS = "com.ibm.as400.access.AS400JDBCDriver"
DEFAULT_JAR = "/opt/jtopen/jt400.jar"
TABLE_TYPES = frozenset({"TABLE", "VIEW", "MATERIALIZED QUERY TABLE"})
# java.sql.Types: BINARY, VARBINARY, LONGVARBINARY, ROWID, BLOB. JTOpen reports CHAR and
# VARCHAR FOR BIT DATA (CCSID 65535) as BINARY and VARBINARY.
BINARY_TYPES = frozenset({-2, -3, -4, -8, 2004})


def quote(name: str) -> str:
    """An SQL delimited identifier."""
    return '"' + name.replace('"', '""') + '"'


def properties(user: str, password: str, tls: bool) -> dict[str, str]:
    """The JTOpen connection properties (JDBC properties of the IBM Toolbox for Java)."""
    return {"user": user, "password": password, "secure": "true" if tls else "false",
            "access": "read only", "naming": "sql", "date format": "iso", "prompt": "false"}


def jdbc_connect(jar: str, host: str, props: dict[str, str]) -> Any:
    """A java.sql.Connection to the system, through JPype. The JVM is started once per
    process, with the jar on its class path."""
    try:
        import jpype
    except ImportError:
        raise SourceError("db2i_driver_missing") from None
    if not Path(jar).is_file():
        raise SourceError("db2i_driver_missing")
    if not jpype.isJVMStarted():
        try:
            jpype.startJVM(classpath=[jar], convertStrings=True)
        except Exception:  # no Java runtime, or one that does not start
            raise SourceError("java_runtime_missing") from None
    try:
        jpype.JClass(DRIVER_CLASS)  # registers the driver with DriverManager
    except Exception:  # a JVM started earlier without this jar
        raise SourceError("db2i_driver_missing") from None
    try:
        java_props = jpype.JClass("java.util.Properties")()
        for key, value in props.items():
            java_props.setProperty(key, value)
        return jpype.JClass("java.sql.DriverManager").getConnection(f"jdbc:as400://{host}",
                                                                     java_props)
    except Exception:  # the message may name the host or the user
        raise SourceError("db2i_connect_failed") from None


class Jdbc:
    """The JDBC calls the connector makes, on a java.sql.Connection (or a fake with the same
    methods). Every failure below is the caller's fixed code."""

    def __init__(self, conn: Any):
        self.conn = conn

    def _all(self, result: Any, read: Callable[[Any], Any]) -> list[Any]:
        try:
            out = []
            while result.next():
                out.append(read(result))
            return out
        finally:
            result.close()

    def tables(self, library: str) -> list[str]:
        meta = self.conn.getMetaData()
        rows = self._all(meta.getTables(None, library, "%", None), lambda r: (
            r.getString("TABLE_SCHEM"), r.getString("TABLE_NAME"), r.getString("TABLE_TYPE")))
        return sorted({name for schema, name, kind in rows
                       if schema == library and kind in TABLE_TYPES})

    def columns(self, library: str, table: str) -> list[tuple[str, str, int]]:
        """(name, type name, java.sql.Types code) in column order."""
        meta = self.conn.getMetaData()
        rows = self._all(meta.getColumns(None, library, table, "%"), lambda r: (
            r.getString("TABLE_SCHEM"), r.getString("TABLE_NAME"), r.getInt("ORDINAL_POSITION"),
            r.getString("COLUMN_NAME"), r.getString("TYPE_NAME"), r.getInt("DATA_TYPE")))
        return [(name, str(type_name).upper(), int(code))
                for schema, name_of, _, name, type_name, code in sorted(rows, key=lambda r: r[2])
                if schema == library and name_of == table]

    def primary_key(self, library: str, table: str) -> list[str]:
        meta = self.conn.getMetaData()
        rows = self._all(meta.getPrimaryKeys(None, library, table), lambda r: (
            r.getString("TABLE_SCHEM"), r.getString("TABLE_NAME"), r.getInt("KEY_SEQ"),
            r.getString("COLUMN_NAME")))
        return [name for schema, name_of, _, name in sorted(rows, key=lambda r: r[2])
                if schema == library and name_of == table]

    def query(self, sql: str, width: int) -> list[tuple[str | None, ...]]:
        """Every row of a query, each cell as the driver's text (None for NULL)."""
        statement = self.conn.prepareStatement(sql)
        try:
            statement.setQueryTimeout(STATEMENT_TIMEOUT_MS // 1000)
            return self._all(statement.executeQuery(), lambda r: tuple(
                r.getString(index) for index in range(1, width + 1)))
        finally:
            statement.close()


class Db2iConnector:
    kind = "db2i"
    resample = True  # a database changes in place (gap O1)

    def __init__(self, host: str, user: str, password_secret: str, libraries: list[str], *,
                 include: list[str] | None = None, exclude: list[str] | None = None,
                 mode: str = "sampled", sample_rows: int = 1000, tls: bool = True,
                 driver_jar: str = DEFAULT_JAR, mask: Callable[[str], str] = lambda name: name,
                 connect: Callable[[str, str, dict[str, str]], Any] | None = None):
        self.host, self.user, self.password_secret = host, user, password_secret
        self.libraries = libraries
        self.include = include or ["*"]
        self.exclude = exclude or []
        self.mode = mode
        self.sample_rows = sample_rows
        self.tls = tls
        self.driver_jar = driver_jar
        self.mask = mask
        self._connect = connect
        self.stats = {"tables": 0, "binary_columns_skipped": 0}
        self.retention_rules: list[Any] = []  # set by the runner (retention_policy.py)
        self.now_ms = 0
        self._jdbc: Jdbc | None = None

    def __repr__(self) -> str:
        return "Db2iConnector(<hidden>)"

    # --- connection ---------------------------------------------------------------
    def jdbc(self) -> Jdbc:
        if self._jdbc is None:
            password = read_secret(self.password_secret, "db2i_password_secret_unreadable")
            connect = self._connect or jdbc_connect
            self._jdbc = Jdbc(connect(self.driver_jar, self.host,
                                      properties(self.user, password, self.tls)))
        return self._jdbc

    def close(self) -> None:
        if self._jdbc is not None:
            try:
                self._jdbc.conn.close()
            except Exception:  # closing is best effort; the message may name the host
                pass
            self._jdbc = None

    # --- listing --------------------------------------------------------------------
    def _selected(self, qualified: str, table: str) -> bool:
        def matches(patterns: list[str]) -> bool:
            return any(fnmatch.fnmatch(qualified, p) or fnmatch.fnmatch(table, p) for p in patterns)

        return matches(self.include) and not matches(self.exclude)

    def list_assets(self) -> Iterator[AssetRef]:
        jdbc = self.jdbc()
        try:
            found = [(library, table) for library in self.libraries
                     for table in jdbc.tables(library)]
        except Exception:
            raise SourceError("sql_catalog_unreadable") from None
        for library, table in found:
            locator = f"{library}.{table}"
            if not self._selected(locator, table):
                continue
            self.stats["tables"] += 1
            yield AssetRef(locator=locator, filename=f"{table}.sqltable",
                           digest=f"db2i:{self.mode}", metadata={"kind": "table", "schema": library})

    def refs_for(self, locators: list[str]) -> list[AssetRef]:  # no change watch for databases
        raise SourceError("watch_not_supported")

    # --- reading ----------------------------------------------------------------
    @staticmethod
    def _names(ref: AssetRef) -> tuple[str, str]:
        library = str(ref.metadata["schema"])
        return library, ref.locator[len(library) + 1:]

    def _columns(self, ref: AssetRef) -> list[tuple[str, str, int]]:
        library, table = self._names(ref)
        try:
            columns = self.jdbc().columns(library, table)
        except SourceError:
            raise
        except Exception:
            raise AssetReadError("sql_table_unreadable") from None
        if not columns:
            raise AssetReadError("sql_table_unreadable")
        return columns

    def probe(self, ref: AssetRef) -> None:
        """Read one row (for `sources test`)."""
        library, table = self._names(ref)
        columns = self._columns(ref)
        names = ", ".join(quote(name) for name, _, _ in columns)
        try:
            self.jdbc().query(f"SELECT {names} FROM {quote(library)}.{quote(table)} "
                              "FETCH FIRST 1 ROWS ONLY", len(columns))
        except Exception:
            raise AssetReadError("sql_read_failed") from None

    def read(self, ref: AssetRef) -> bytes:
        raise AssetReadError("sql_tables_are_read_as_rows")

    def scan(self, ref: AssetRef) -> tuple[list[Document], str, dict[str, Any]]:
        """(documents, coverage, extra metadata) for one table, as SqlConnector.scan."""
        library, table = self._names(ref)
        columns = self._columns(ref)
        binary = [name for name, _, code in columns if code in BINARY_TYPES]
        textual = [(name, type_name) for name, type_name, code in columns
                   if code not in BINARY_TYPES]
        self.stats["binary_columns_skipped"] += len(binary)
        extra: dict[str, Any] = {
            "columns": len(columns),
            "column_names": sorted(self.mask(name) for name, _, _ in columns),
            "binary_columns_skipped": sorted(self.mask(name) for name in binary)}

        if self.mode == "metadata_only":
            candidates = [{"column": self.mask(name), "entity": entity}
                          for name, _, _ in columns for entity in name_candidates(name)]
            return [], "metadata_only", {**extra, "name_based_candidates": candidates}

        whole = "partial:binary_columns_skipped" if binary else "full"
        if not textual:
            return [], whole, {**extra, "rows_total": None}
        source = f"{quote(library)}.{quote(table)}"
        try:
            jdbc = self.jdbc()
            total = int(jdbc.query(f"SELECT COUNT(*) FROM {source}", 1)[0][0] or 0)
            to_read = total if self.mode == "full" else min(total, self.sample_rows)
            if to_read * len(textual) > MAX_CELLS:
                # Refuse before reading: the rows would be held in memory.
                raise ScanError("sql_table_too_large")
            rows = self._rows(jdbc, library, table, source, [n for n, _ in textual], total)
        except (ScanError, SourceError):
            raise
        except Exception:
            raise AssetReadError("sql_read_failed") from None
        return rows_result(textual, rows, total, False, whole, extra, mask=self.mask,
                           retention_rules=self.retention_rules, now_ms=self.now_ms)

    def _rows(self, jdbc: Jdbc, library: str, table: str, source: str, names: list[str],
              total: int) -> list[tuple[Any, ...]]:
        """As SqlConnector._rows: every row, or the newest by primary key and random rows
        not already taken (gap O2)."""
        selected = ", ".join(quote(name) for name in names)
        width = len(names)
        if self.mode == "full" or total <= self.sample_rows:
            return list(jdbc.query(f"SELECT {selected} FROM {source}", width))
        pk = jdbc.primary_key(library, table)
        limit = int(self.sample_rows)
        if not pk:
            return list(jdbc.query(f"SELECT {selected} FROM {source} ORDER BY RAND() "
                                   f"FETCH FIRST {limit} ROWS ONLY", width))
        keys = ", ".join(quote(name) for name in pk)
        newest_order = ", ".join(f"{quote(name)} DESC" for name in pk)
        picked: dict[tuple[Any, ...], tuple[Any, ...]] = {}
        for row in jdbc.query(f"SELECT {selected}, {keys} FROM {source} ORDER BY {newest_order} "
                              f"FETCH FIRST {limit // 2} ROWS ONLY", width + len(pk)):
            picked[tuple(row[width:])] = tuple(row[:width])
        for row in jdbc.query(f"SELECT {selected}, {keys} FROM {source} ORDER BY RAND() "
                              f"FETCH FIRST {limit} ROWS ONLY", width + len(pk)):
            if len(picked) >= limit:
                break
            picked.setdefault(tuple(row[width:]), tuple(row[:width]))
        return list(picked.values())
