import logging
import os

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.api import router as api_router
from app.database import get_engine

logger = logging.getLogger(__name__)
app = FastAPI(title="Twiggy Genie")
app.include_router(api_router)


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
        with get_engine(database_url).connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError:
        logger.exception("Database health check failed")
        return JSONResponse(
            status_code=503,
            content={"status": "unhealthy", "database": "unavailable"},
        )

    return {"status": "ok", "database": "ok"}
