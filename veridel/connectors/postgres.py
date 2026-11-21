from __future__ import annotations

from typing import Iterator

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from .base import Connector, ConnectorDown, PermanentError, Receipt, Record, flatten


class PostgresConnector(Connector):
    kind = "database"
    capabilities = frozenset({"delete", "anonymise"})

    def __init__(self, dsn: str, system: str = "postgres", schema: str = "public"):
        self.dsn, self.system, self.schema = dsn, system, schema
        self._meta: dict | None = None

    def _conn(self):
        try:
            return psycopg.connect(self.dsn, row_factory=dict_row, connect_timeout=5)
        except psycopg.OperationalError as e:
            raise ConnectorDown(f"postgres unreachable: {e.__class__.__name__}") from e

    def ping(self) -> None:
        with self._conn() as c:
            c.execute("select 1")

    def meta(self) -> dict:
        """Tables, primary keys and foreign keys (introspected, so it works on any schema)."""
        if self._meta is None:
            with self._conn() as c:
                tables = [r["table_name"] for r in c.execute(
                    "select table_name from information_schema.tables where table_schema=%s and table_type='BASE TABLE' order by 1",
                    (self.schema,))]
                pks: dict[str, list[str]] = {}
                for r in c.execute("""
                    select tc.table_name, kcu.column_name from information_schema.table_constraints tc
                    join information_schema.key_column_usage kcu on tc.constraint_name=kcu.constraint_name
                     and tc.table_schema=kcu.table_schema
                    where tc.constraint_type='PRIMARY KEY' and tc.table_schema=%s order by kcu.ordinal_position""",
                                   (self.schema,)):
                    pks.setdefault(r["table_name"], []).append(r["column_name"])
                fks = [dict(r) for r in c.execute("""
                    select tc.table_name as child, kcu.column_name as child_col,
                           ccu.table_name as parent, ccu.column_name as parent_col, rc.delete_rule
                    from information_schema.table_constraints tc
                    join information_schema.key_column_usage kcu on tc.constraint_name=kcu.constraint_name
                    join information_schema.constraint_column_usage ccu on tc.constraint_name=ccu.constraint_name
                    join information_schema.referential_constraints rc on tc.constraint_name=rc.constraint_name
                    where tc.constraint_type='FOREIGN KEY' and tc.table_schema=%s""", (self.schema,))]
                cols = {}
                for r in c.execute("select table_name, column_name, data_type from information_schema.columns "
                                   "where table_schema=%s order by ordinal_position", (self.schema,)):
                    cols.setdefault(r["table_name"], {})[r["column_name"]] = r["data_type"]
            self._meta = {"tables": tables, "pks": pks, "fks": fks, "columns": cols}
        return self._meta

    def _record(self, table: str, row: dict) -> Record:
        pk = {k: row[k] for k in self.meta()["pks"].get(table, [])}
        return Record(self.system, table, {"table": table, "pk": pk}, flatten(row))

    def records(self) -> Iterator[Record]:
        m = self.meta()
        with self._conn() as c:
            for t in m["tables"]:
                for row in c.execute(sql.SQL("select * from {}").format(sql.Identifier(t))):
                    yield self._record(t, row)

    def get(self, locator: dict) -> Record | None:
        t, pk = locator["table"], locator["pk"]
        where = sql.SQL(" and ").join(sql.SQL("{} = %s").format(sql.Identifier(k)) for k in pk)
        with self._conn() as c:
            row = c.execute(sql.SQL("select * from {} where ").format(sql.Identifier(t)) + where,
                            list(pk.values())).fetchone()
        return self._record(t, row) if row else None

    def apply(self, action, locator, fields=None, context=None) -> Receipt:
        t, pk = locator["table"], locator["pk"]
        if t not in self.meta()["tables"]:
            raise PermanentError(f"unknown table {t}")
        where = sql.SQL(" and ").join(sql.SQL("{} = %s").format(sql.Identifier(k)) for k in pk)
        params = list(pk.values())
        with self._conn() as c:
            if action == "delete":
                cur = c.execute(sql.SQL("delete from {} where ").format(sql.Identifier(t)) + where, params)
                return Receipt(self.system, locator, action, True,
                               "deleted" if cur.rowcount else "already absent (idempotent no-op)")
            if action == "anonymise":
                cols = self.meta()["columns"][t]
                json_keys: dict[str, list[str]] = {}
                null_cols: list[str] = []
                for f in fields or []:
                    col, _, sub = f.partition(".")
                    if col not in cols or col in pk:
                        continue
                    if sub and cols[col] == "jsonb":
                        json_keys.setdefault(col, []).append(sub.split(".")[0])
                    else:
                        null_cols.append(col)
                sets, set_params = [], []
                for col in dict.fromkeys(null_cols):
                    sets.append(sql.SQL("{} = NULL").format(sql.Identifier(col)))
                for col, keys in json_keys.items():
                    if col in null_cols:
                        continue
                    sets.append(sql.SQL("{c} = {c} - %s::text[]").format(c=sql.Identifier(col)))
                    set_params.append(sorted(set(keys)))
                if not sets:
                    return Receipt(self.system, locator, action, True, "nothing to anonymise")
                stmt = sql.SQL("update {} set ").format(sql.Identifier(t)) + sql.SQL(", ").join(sets) + sql.SQL(" where ") + where
                cur = c.execute(stmt, set_params + params)
                return Receipt(self.system, locator, action, True,
                               f"nulled {len(sets)} field(s)" if cur.rowcount else "row absent (idempotent no-op)")
        raise PermanentError(f"postgres cannot {action}")

    def referencing(self, table: str, pk: dict) -> list[tuple[str, dict]]:
        """Rows in child tables whose FK points at this row: (child_table, child pk dict)."""
        out = []
        with self._conn() as c:
            for fk in self.meta()["fks"]:
                if fk["parent"] != table or fk["parent_col"] not in pk:
                    continue
                child_pk = self.meta()["pks"].get(fk["child"], [])
                q = sql.SQL("select {} from {} where {} = %s").format(
                    sql.SQL(", ").join(map(sql.Identifier, child_pk)), sql.Identifier(fk["child"]),
                    sql.Identifier(fk["child_col"]))
                for row in c.execute(q, [pk[fk["parent_col"]]]):
                    out.append((fk["child"], dict(row)))
        return out
