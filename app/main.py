import logging
import os
from functools import lru_cache

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.engine import Engine

load_dotenv()

logger = logging.getLogger(__name__)
app = FastAPI(title="Twiggy Genie")


def _sqlalchemy_url(database_url: str) -> str:
    if database_url.startswith("postgres://"):
        return database_url.replace("postgres://", "postgresql+psycopg://", 1)
    if database_url.startswith("postgresql://"):
        return database_url.replace("postgresql://", "postgresql+psycopg://", 1)
    return database_url


@lru_cache(maxsize=4)
def _get_engine(database_url: str) -> Engine:
    return create_engine(_sqlalchemy_url(database_url), pool_pre_ping=True)


@app.get("/health", response_model=None)
def health_check() -> JSONResponse | dict[str, str]:
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        return JSONResponse(
            status_code=503,
            content={
                "status": "unhealthy",
                "database": "DATABASE_URL is not configured",
            },
        )

    try:
        with _get_engine(database_url).connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError:
        logger.exception("Database health check failed")
        return JSONResponse(
            status_code=503,
            content={"status": "unhealthy", "database": "unavailable"},
        )

    return {"status": "ok", "database": "ok"}
