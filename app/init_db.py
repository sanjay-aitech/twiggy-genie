from sqlalchemy.engine import Engine

from app.database import get_database_url, get_engine
from app.models import Base


def initialize_schema(engine: Engine | None = None) -> None:
    if engine is None:
        engine = get_engine(get_database_url())
    Base.metadata.create_all(bind=engine)


if __name__ == "__main__":
    initialize_schema()
    print("Database tables are ready.")
