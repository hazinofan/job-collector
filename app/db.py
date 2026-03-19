import logging

from sqlalchemy import create_engine, inspect
from sqlalchemy.schema import CreateColumn
from sqlalchemy.orm import sessionmaker, declarative_base
from app.config import settings

is_sqlite = settings.DATABASE_URL.startswith("sqlite")

connect_args = {"check_same_thread": False} if is_sqlite else {}

engine = create_engine(
    settings.DATABASE_URL,
    connect_args=connect_args,
    pool_pre_ping=True,   
    echo=False            
)

SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine
)

Base = declarative_base()
logger = logging.getLogger(__name__)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def sync_missing_columns() -> None:
    """
    Add columns that exist in SQLAlchemy models but are missing in the live DB.
    This is a lightweight fallback for environments without migrations.
    """
    inspector = inspect(engine)
    table_preparer = engine.dialect.identifier_preparer

    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if not inspector.has_table(table.name):
                continue

            existing_columns = {
                column["name"] for column in inspector.get_columns(table.name)
            }
            missing_columns = [
                column for column in table.columns if column.name not in existing_columns
            ]

            if not missing_columns:
                continue

            quoted_table_name = table_preparer.quote(table.name)

            for column in missing_columns:
                column_ddl = str(CreateColumn(column).compile(dialect=engine.dialect))
                alter_sql = (
                    f"ALTER TABLE {quoted_table_name} ADD COLUMN {column_ddl}"
                )
                conn.exec_driver_sql(alter_sql)
                logger.info(
                    "[db] Added missing column '%s' on table '%s'",
                    column.name,
                    table.name,
                )
