"""Maps application errors to HTTP responses, so use cases never raise HTTPException."""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.application.errors import InvalidInputError, NotFoundError
from app.services.rate_limit_service import RateLimitExceeded

_STATUS_BY_ERROR = {
    NotFoundError: 404,
    InvalidInputError: 400,
}


def register_exception_handlers(app: FastAPI) -> None:
    for error_type, status_code in _STATUS_BY_ERROR.items():

        async def handler(_: Request, exc: Exception, status_code=status_code):
            return JSONResponse(status_code=status_code, content={"detail": exc.message})

        app.add_exception_handler(error_type, handler)

    app.add_exception_handler(RateLimitExceeded, _too_many_requests)


async def _too_many_requests(_: Request, exc: RateLimitExceeded) -> JSONResponse:
    if exc.retry_after < 60:
        wait = f"{exc.retry_after} seconds"
    else:
        minutes = -(-exc.retry_after // 60)
        wait = f"{minutes} minute{'s' if minutes > 1 else ''}"
    return JSONResponse(
        status_code=429,
        content={"detail": f"Too many requests. Please try again in {wait}."},
        headers={"Retry-After": str(exc.retry_after)},
    )
