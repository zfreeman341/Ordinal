from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import Session, sessionmaker

from ordinal_api.persistence.models import Base


class Database:
    """Owns the application's SQLite connection pool and lifecycle."""

    def __init__(self, url: str) -> None:
        self.engine = create_engine(
            url,
            connect_args={"check_same_thread": False} if url.startswith("sqlite") else {},
        )
        self.session_factory = sessionmaker(
            bind=self.engine,
            expire_on_commit=False,
        )

        if url.startswith("sqlite"):
            event.listen(self.engine, "connect", self._configure_sqlite)

    @staticmethod
    def _configure_sqlite(dbapi_connection: Any, _: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.close()

    def initialize(self) -> None:
        database_path = self.engine.url.database
        if database_path and database_path != ":memory:":
            Path(database_path).parent.mkdir(parents=True, exist_ok=True)

        self._migrate_legacy_schema()
        Base.metadata.create_all(self.engine)
        self.check_connection()

    def _migrate_legacy_schema(self) -> None:
        inspector = inspect(self.engine)
        if "draft_sessions" not in inspector.get_table_names():
            return

        columns = {column["name"] for column in inspector.get_columns("draft_sessions")}
        if "draft_position" not in columns:
            with self.engine.begin() as connection:
                connection.execute(
                    text(
                        "ALTER TABLE draft_sessions "
                        "ADD COLUMN draft_position INTEGER NOT NULL DEFAULT 1"
                    )
                )
        if "scoring_preset" not in columns:
            with self.engine.begin() as connection:
                connection.execute(
                    text(
                        "ALTER TABLE draft_sessions "
                        "ADD COLUMN scoring_preset VARCHAR(20) NOT NULL DEFAULT 'espn'"
                    )
                )
        if "roster_config" not in columns:
            with self.engine.begin() as connection:
                connection.exec_driver_sql(
                    "ALTER TABLE draft_sessions "
                    "ADD COLUMN roster_config JSON NOT NULL DEFAULT "
                    """'{"qb":1,"rb":2,"wr":2,"te":1,"flex":1,"dst":1,"k":1,"bench":6}'"""
                )

    def session(self) -> Session:
        return self.session_factory()

    def check_connection(self) -> None:
        with self.engine.connect() as connection:
            connection.execute(text("SELECT 1"))

    def close(self) -> None:
        self.engine.dispose()
