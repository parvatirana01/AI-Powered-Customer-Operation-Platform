from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api.routes import router as api_router
from app.domain.exceptions import DomainError
from app.health import get_health_status

app = FastAPI(
    title="AI-Powered Customer Operations & Intelligence Platform",
    version="0.1.0",
)


@app.exception_handler(DomainError)
def domain_error_handler(_request: Request, exc: DomainError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": str(exc)})


@app.get("/health")
def health() -> dict[str, str]:
    return get_health_status()


app.include_router(api_router)
