"""Run the store-backed tests on Postgres as well as SQLite (M13).

With ``QEDRA_TEST_DATABASE_URL=postgresql+psycopg://user:pw@host:port/db`` set, every SQLite URL a test hands to
``make_engine`` is redirected to a fresh Postgres schema of that database, while the production ``make_engine`` (and so
its Postgres writer lock) still builds the engine. ``:memory:`` gets a new schema per call; a SQLite file URL maps to
one schema, so two engines opened on "the same file" share one Postgres database, as the concurrency tests need.
Without the variable nothing changes.
"""

from __future__ import annotations

import itertools
import os
import sys
from collections.abc import Iterator
from typing import Any

import pytest

PG_URL = os.environ.get("QEDRA_TEST_DATABASE_URL", "")


def pytest_report_header() -> str:
    return f"store backend: {'postgres (QEDRA_TEST_DATABASE_URL)' if PG_URL else 'sqlite'}"


if PG_URL:
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import Engine

    from qedra.core.runtime import store as _store

    _ORIGINAL = _store.make_engine
    _counter = itertools.count()
    _by_file: dict[str, str] = {}
    _created: list[str] = []
    _admin = create_engine(PG_URL, isolation_level="AUTOCOMMIT", pool_size=1)

    def _schema(url: str) -> str:
        key = None if ":memory:" in url else url
        if key is not None and key in _by_file:
            return _by_file[key]
        name = f"qt_{os.getpid()}_{next(_counter)}"
        with _admin.connect() as c:
            c.execute(text(f'CREATE SCHEMA "{name}"'))
        _created.append(name)
        if key is not None:
            _by_file[key] = name
        return name

    @pytest.fixture(autouse=True)
    def _postgres_store(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
        engines: list[Engine] = []

        def make_engine(url: str = "sqlite:///:memory:") -> Engine:
            if not url.startswith("sqlite"):
                return _ORIGINAL(url)
            sep = "&" if "?" in PG_URL else "?"
            eng = _ORIGINAL(f"{PG_URL}{sep}options=-csearch_path%3D{_schema(url)}")
            engines.append(eng)
            if len(engines) > 20:  # property tests build an engine per example: close the oldest pools
                engines.pop(0).dispose()  # (a disposed engine still works: it reconnects on demand)
            return eng

        for mod in list(sys.modules.values()):
            if mod is not None and getattr(mod, "make_engine", None) is _ORIGINAL:
                monkeypatch.setattr(mod, "make_engine", make_engine)
        yield
        for eng in engines:
            eng.dispose()
        _by_file.clear()

    def pytest_sessionfinish(session: Any, exitstatus: int) -> None:
        with _admin.connect() as c:
            for name in _created:
                c.execute(text(f'DROP SCHEMA IF EXISTS "{name}" CASCADE'))
        _admin.dispose()
