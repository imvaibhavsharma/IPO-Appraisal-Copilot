"""
FastAPI application entry point. Exposes /health (unprefixed), mounts every API router under /api/v1
(docs/api-contract.md §1) and installs the contract's error envelope.

Inputs:   settings from config.py
Outputs:  ASGI app `app`
Tests:    tests/test_health.py, tests/test_api_foundations.py (routers mounted, envelope on unknown routes)
Design:   docs/design.md §11; docs/api-contract.md
Status:   done (see docs/file-ownership.md)
"""

from fastapi import FastAPI

from app.api import audit, cases, documents, exceptions, fields, jobs, metrics, outputs, policy, review, session
from app.api.errors import install_error_handlers
from app.config import settings

API_PREFIX = "/api/v1"

app = FastAPI(title="IPO Appraisal Copilot", version="0.1.0")
install_error_handlers(app)


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "env": settings.env, "llm_provider": settings.llm_provider}


for _module in (session, cases, documents, fields, metrics, policy, exceptions, review, outputs, jobs, audit):
    app.include_router(_module.router, prefix=API_PREFIX, tags=[_module.__name__.rsplit(".", 1)[-1]])
