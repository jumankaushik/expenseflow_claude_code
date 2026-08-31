"""FastAPI application entry point for ExpenseFlow."""

from fastapi import FastAPI

from app.db import init_db
from app.routes import router

app = FastAPI(title="ExpenseFlow API")
app.include_router(router)


@app.on_event("startup")
def on_startup() -> None:
    """Create database tables if they don't already exist."""
    init_db()
