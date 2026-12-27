import os
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker, declarative_base


BACKEND_DIR = Path(__file__).resolve().parents[1]
DEFAULT_DB_PATH = BACKEND_DIR / "math_agent.db"


def database_url_from_environment() -> str:
    """Return a stable SQLite URL, independent of the process working directory.

    ``MATH_AGENT_DB_PATH`` is shared with the backup and restore scripts, so an
    operator can move durable data without having the web app and maintenance
    commands accidentally operate on different database files.
    """
    configured_path = os.getenv("MATH_AGENT_DB_PATH")
    db_path = Path(configured_path).expanduser() if configured_path else DEFAULT_DB_PATH
    db_path = db_path.resolve()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{db_path}"


DATABASE_URL = database_url_from_environment()


engine = create_engine(
    DATABASE_URL,
    connect_args={
        "check_same_thread": False
    }
)


def configure_sqlite_connection(dbapi_connection, _connection_record=None):
    """Apply safe concurrency PRAGMAs for SQLite connections."""
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA temp_store=MEMORY")
        db_list = cursor.execute("PRAGMA database_list").fetchall()
        is_file_db = any(row[1] == "main" and row[2] for row in db_list)
        if is_file_db:
            cursor.execute("PRAGMA journal_mode=WAL")
        if os.getenv("MATH_AGENT_SQLITE_FOREIGN_KEYS") == "1":
            cursor.execute("PRAGMA foreign_keys=ON")
    finally:
        cursor.close()


event.listen(engine, "connect", configure_sqlite_connection)


SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine
)


Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
