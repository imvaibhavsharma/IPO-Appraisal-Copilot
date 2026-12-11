"""
FastAPI application entry point. Mounts routers and exposes /health.

Inputs:   settings from config.py
Outputs:  ASGI app `app`
Tests:    tests/test_health.py (implemented)
Design:   docs/design.md §11
Status:   done (see docs/file-ownership.md)
"""

from fastapi import FastAPI

from app.config import settings

app = FastAPI(title="IPO Appraisal Copilot", version="0.1.0")


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "env": settings.env, "llm_provider": settings.llm_provider}


# Routers are mounted here as they are implemented, e.g.:
# from app.api import cases
# app.include_router(cases.router, prefix="/cases", tags=["cases"])
