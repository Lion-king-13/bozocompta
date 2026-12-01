"""Format d'erreur unique pour toute l'API (contrat docs/partie-b/CONTRATS_API.md) :

    {"error": {"code": "INVALID_FILE", "message": "...", "details": [{"field": "ligne 3", "message": "..."}]}}

Codes compris par le frontend : INVALID_FILE, AI_UNAVAILABLE, AI_QUOTA_EXCEEDED, UNAUTHENTICATED,
FORBIDDEN, NOT_FOUND, CONFLICT, VALIDATION_ERROR, RATE_LIMITED, SERVER_ERROR.
"""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

log = logging.getLogger("cashlens")

FieldErrors = list[dict[str, str]]


class AppError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400, details: FieldErrors | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details: FieldErrors = list(details or [])


class NotFound(AppError):
    def __init__(self, what: str = "Ressource"):
        super().__init__("NOT_FOUND", f"{what} introuvable.", 404)


def forbidden(message: str = "Vous n'avez pas les droits nécessaires pour cette action.") -> AppError:
    return AppError("FORBIDDEN", message, 403)


def conflict(message: str, details: FieldErrors | None = None) -> AppError:
    return AppError("CONFLICT", message, 409, details)


def validation_error(field: str, message: str) -> AppError:
    return AppError("VALIDATION_ERROR", message, 422, [{"field": field, "message": message}])


def invalid_file(details: FieldErrors) -> AppError:
    return AppError("INVALID_FILE", "Le fichier importé n'est pas valide.", 422, details)


_STATUS_CODES = {
    400: "VALIDATION_ERROR",
    401: "UNAUTHENTICATED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    405: "NOT_FOUND",
    409: "CONFLICT",
    422: "VALIDATION_ERROR",
    429: "RATE_LIMITED",
}


def _body(code: str, message: str, details: FieldErrors | None = None) -> dict:
    return {"error": {"code": code, "message": message, "details": details or []}}


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError):
        return JSONResponse(status_code=exc.status_code, content=_body(exc.code, exc.message, exc.details))

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError):
        details = [
            {"field": ".".join(str(p) for p in e["loc"] if p not in ("body", "query", "path", "form")), "message": e["msg"]}
            for e in exc.errors()
        ]
        return JSONResponse(status_code=422, content=_body("VALIDATION_ERROR", "Certaines données envoyées sont invalides.", details))

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, exc: StarletteHTTPException):
        code = _STATUS_CODES.get(exc.status_code, "SERVER_ERROR")
        message = "Ressource introuvable." if code == "NOT_FOUND" else str(exc.detail)
        return JSONResponse(status_code=exc.status_code, content=_body(code, message))

    @app.exception_handler(Exception)
    async def _unexpected(_: Request, exc: Exception):
        log.exception("Erreur inattendue", exc_info=exc)
        return JSONResponse(status_code=500, content=_body("SERVER_ERROR", "Erreur interne du serveur."))
