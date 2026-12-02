import secrets
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, Field, SecretStr

from .config import Settings
from .store import Conflict, Missing, Store


class DestinationInput(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    signing_secret: SecretStr = Field(min_length=32, max_length=256)


class EventInput(BaseModel):
    destination_id: str
    payload: dict


def create_app(settings=None, store=None):
    settings = settings or Settings.from_env()
    store = store or Store(settings.db_path)

    @asynccontextmanager
    async def lifespan(app):
        store.migrate()
        yield

    app = FastAPI(title="Webhook Delivery Platform", version="1.0.0", lifespan=lifespan)

    api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)

    def authenticated(x_api_key: str | None = Depends(api_key_header)):
        if not x_api_key or not secrets.compare_digest(x_api_key, settings.api_key):
            raise HTTPException(401, "Invalid API key")

    @app.exception_handler(Conflict)
    async def conflict(request, exc):
        from fastapi.responses import JSONResponse

        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.exception_handler(Missing)
    async def missing(request, exc):
        from fastapi.responses import JSONResponse

        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.get("/health")
    def health():
        with store.connection() as db:
            db.execute("SELECT 1").fetchone()
        return {"status": "ok"}

    @app.post("/api/destinations", status_code=201, dependencies=[Depends(authenticated)])
    def destination(body: DestinationInput):
        if body.name not in settings.destinations:
            raise HTTPException(400, "Destination name is not configured in DESTINATION_URLS")
        return store.create_destination(
            body.name, settings.destinations[body.name], body.signing_secret.get_secret_value()
        )

    @app.post("/api/events", status_code=202, dependencies=[Depends(authenticated)])
    def event(
        body: EventInput,
        idempotency_key: Annotated[
            str, Header(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9._-]+$")
        ],
    ):
        try:
            return store.enqueue(body.destination_id, idempotency_key, body.payload)
        except ValueError as exc:
            raise HTTPException(413, str(exc)) from exc

    @app.get("/api/deliveries", dependencies=[Depends(authenticated)])
    def deliveries(limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
        return store.list_deliveries(limit, offset)

    @app.get("/api/deliveries/{identity}", dependencies=[Depends(authenticated)])
    def delivery(identity: str):
        return store.get(identity)

    @app.post(
        "/api/deliveries/{identity}/retry", status_code=202, dependencies=[Depends(authenticated)]
    )
    def retry(identity: str):
        return store.retry(identity)

    return app
