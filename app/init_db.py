from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.database import get_database_url, get_engine
from app.models import Base


def initialize_schema(engine: Engine | None = None) -> None:
    if engine is None:
        engine = get_engine(get_database_url())
    Base.metadata.create_all(bind=engine)
    if engine.dialect.name == "postgresql":
        with engine.begin() as connection:
            for table in Base.metadata.tables.values():
                table_name = engine.dialect.identifier_preparer.quote(table.name)
                connection.execute(
                    text(f"ALTER TABLE {table_name} ENABLE ROW LEVEL SECURITY")
                )


if __name__ == "__main__":
    initialize_schema()
    print("Database tables are ready.")
