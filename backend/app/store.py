"""Durable module records; a write transaction holds its snapshot through validation.

每个模块在 SQLite 中占一行 ``modules(name, records)``，records 是整表 JSON。
一次 ``edit(module)`` 开启 ``BEGIN IMMEDIATE`` 写事务，事务内通过 ``store.rows(other)``
读到的其它模块记录也会被缓存，并在提交时一并写回——这样结算流程可以在同一个事务里
同时回写结算单、纠错票（feedback）、格子报告、报告引用和性能指标，避免“只在对比
分支上看起来已办”。

``idempotency`` 表承担跨请求的去重键（重复送达、同票并发提交、同一案例只扣一次）。
"""

from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sqlite3

from app.seed import SEED_ROWS


class _TxState:
    """一次写事务的上下文：持有连接和事务内已加载/改写的模块快照。"""

    __slots__ = ("db", "modules")

    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.modules: dict[str, list] = {}


class Store:
    def __init__(self):
        self.path = Path(os.environ.get("WORKBENCH_DB", "runtime/workbench.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.active = ContextVar("workbench_transaction", default=None)
        with closing(self.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS idempotency ("
                "scope TEXT NOT NULL, "
                "key TEXT NOT NULL, "
                "created_at TEXT NOT NULL DEFAULT (datetime('now')), "
                "detail TEXT, "
                "PRIMARY KEY (scope, key))"
            )
            db.executemany(
                "INSERT OR IGNORE INTO modules VALUES (?,?)",
                [
                    (name, json.dumps(rows, ensure_ascii=False))
                    for name, rows in SEED_ROWS.items()
                ],
            )

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    @contextmanager
    def edit(self, module):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            state = _TxState(db)
            # 主模块的快照最先载入，保持与旧行为一致（yield 期间业务直接改写它）。
            state.modules[module] = self.read(db, module)
            token = self.active.set(state)
            try:
                yield state
                # 提交前把事务内触碰过的所有模块快照统一写回，保证跨模块同步回写。
                for name, records in state.modules.items():
                    db.execute(
                        "UPDATE modules SET records=? WHERE name=?",
                        (json.dumps(records, ensure_ascii=False), name),
                    )
            finally:
                self.active.reset(token)

    @staticmethod
    def read(db, module):
        row = db.execute(
            "SELECT records FROM modules WHERE name=?", (module,)
        ).fetchone()
        return json.loads(row[0]) if row else []

    def module_names(self):
        return sorted(SEED_ROWS)

    def rows(self, module):
        active = self.active.get()
        if active is not None:
            records = active.modules.get(module)
            if records is None:
                # 同一事务内首次读取其它模块：从当前写连接读快照并缓存，
                # 业务对该列表的追加/改写会在事务提交时统一持久化。
                records = self.read(active.db, module)
                active.modules[module] = records
            return records
        with closing(self.connect()) as db:
            return self.read(db, module)

    def find(self, module, entry_id):
        return next((row for row in self.rows(module) if row["id"] == entry_id), None)

    def claim_idempotent(self, scope: str, key: str, detail: dict | None = None) -> bool:
        """抢占一个去重键。

        返回 True 表示本次调用首次占有该键（应当执行业务影响）；返回 False 表示
        键已存在（重复送达/并发重复提交/同一案例已结算），调用方必须走幂等分支。
        在写事务内调用时使用当前事务连接，键随事务一起提交或回滚。
        """
        encoded = json.dumps(detail, ensure_ascii=False) if detail is not None else None
        active = self.active.get()
        if active is not None:
            cursor = active.db.execute(
                "INSERT OR IGNORE INTO idempotency (scope, key, detail) VALUES (?, ?, ?)",
                (scope, key, encoded),
            )
            return cursor.rowcount == 1
        with closing(self.connect()) as db:
            cursor = db.execute(
                "INSERT OR IGNORE INTO idempotency (scope, key, detail) VALUES (?, ?, ?)",
                (scope, key, encoded),
            )
            db.commit()
            return cursor.rowcount == 1

    def idempotent_exists(self, scope: str, key: str) -> bool:
        active = self.active.get()
        if active is not None:
            row = active.db.execute(
                "SELECT 1 FROM idempotency WHERE scope=? AND key=?", (scope, key)
            ).fetchone()
            return row is not None
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT 1 FROM idempotency WHERE scope=? AND key=?", (scope, key)
            ).fetchone()
            return row is not None

    def overview(self):
        with closing(self.connect()) as db:
            modules = []
            for key, encoded in db.execute(
                "SELECT name, records FROM modules ORDER BY name"
            ):
                rows = json.loads(encoded)
                modules.append(
                    dict(
                        name=key,
                        created=len(rows),
                        pending=sum(bool(r.get("pending")) for r in rows),
                        abnormal=sum(bool(r.get("abnormal")) for r in rows),
                    )
                )
        cards = [{"label": "业务模块", "value": len(modules)}]
        for field, label in [
            ("created", "记录总数"),
            ("pending", "待处理"),
            ("abnormal", "异常量"),
        ]:
            cards.append({"label": label, "value": sum(row[field] for row in modules)})
        return {"cards": cards, "modules": modules}


store = Store()
