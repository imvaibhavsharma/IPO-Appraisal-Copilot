"""
Error envelope for every API response that is not a success (docs/api-contract.md §1, Errors):

    { "error": { "code": "version_conflict", "message": "...", "details": { ... } } }

Routers raise `ApiError` (or one of the shortcuts below); `install_error_handlers(app)` turns it, FastAPI's own
request validation errors, stray HTTPExceptions and a lost optimistic-lock race into the envelope.

Inputs:   exceptions raised while handling a request
Outputs:  `ApiError` + shortcuts, `install_error_handlers(app)`
Tests:    tests/test_api_foundations.py
Design:   docs/api-contract.md §1
Status:   done (see docs/file-ownership.md)
"""

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.errors import AppendOnlyError

# HTTP status -> default code, for HTTPExceptions raised outside our routers (unknown route, wrong method).
_DEFAULT_CODES = {400: "bad_request", 403: "forbidden", 404: "not_found", 405: "bad_request", 409: "version_conflict",
                  422: "validation_error", 503: "pipeline_busy"}


class ApiError(Exception):
    """An error the contract names. `status` is the HTTP status, `code` the machine-readable code."""

    def __init__(self, status: int, code: str, message: str, details: dict[str, Any] | None = None,
                 headers: dict[str, str] | None = None):
        super().__init__(message)
        self.status, self.code, self.message, self.details, self.headers = status, code, message, details, headers

    def body(self) -> dict[str, Any]:
        return {"error": {"code": self.code, "message": self.message, "details": self.details or {}}}


def bad_request(message: str, **details: Any) -> ApiError:
    return ApiError(400, "bad_request", message, details)


def forbidden(message: str, **details: Any) -> ApiError:
    return ApiError(403, "forbidden", message, details)


def not_found(what: str, ident: Any) -> ApiError:
    return ApiError(404, "not_found", f"{what} not found", {"id": str(ident)})


def version_conflict(latest_version: int, message: str = "The record was changed by someone else") -> ApiError:
    return ApiError(409, "version_conflict", message, {"latest_version": latest_version})


def case_locked(state: str) -> ApiError:
    return ApiError(409, "case_locked", f"Case is {state} and read-only", {"state": state})


def approval_blocked(blockers: list[dict[str, Any]]) -> ApiError:
    return ApiError(409, "approval_blocked", "The case cannot be approved yet: " + "; ".join(
        b["message"] for b in blockers), {"blockers": blockers})


def reason_required(field: str = "reason") -> ApiError:
    return ApiError(422, "reason_required", f"A non-empty {field} is required", {"field": field})


def validation_error(message: str, **details: Any) -> ApiError:
    return ApiError(422, "validation_error", message, details)


def pipeline_busy(state: str, retry_after_seconds: int = 30) -> ApiError:
    return ApiError(503, "pipeline_busy", f"A stage is running (case is {state}); retry later",
                    {"state": state, "retry_after_seconds": retry_after_seconds},
                    headers={"Retry-After": str(retry_after_seconds)})


def _json(err: ApiError) -> JSONResponse:
    return JSONResponse(err.body(), status_code=err.status, headers=err.headers)


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
        return _json(exc)

    @app.exception_handler(RequestValidationError)
    async def _request_validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [{"loc": list(e.get("loc", ())), "msg": e.get("msg", "")} for e in exc.errors()]
        return _json(validation_error("Request does not match the contract", errors=errors))

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = _DEFAULT_CODES.get(exc.status_code, "bad_request")
        return _json(ApiError(exc.status_code, code, str(exc.detail), headers=getattr(exc, "headers", None)))

    @app.exception_handler(IntegrityError)
    async def _integrity(_: Request, exc: IntegrityError) -> JSONResponse:
        # UNIQUE(record_id, version) lost a race: someone saved the same next version first (design §4.10).
        return _json(ApiError(409, "version_conflict", "The record was changed by someone else; refetch and retry"))

    @app.exception_handler(AppendOnlyError)
    async def _append_only(_: Request, exc: AppendOnlyError) -> JSONResponse:
        # A bug, never a user error: an endpoint tried to update or delete an append-only row.
        return _json(ApiError(500, "internal_error", "Append-only record cannot be changed in place"))
