"""FastAPI application entry point for Byte City — Night Watch."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.event_ordering import submit_ordered_event
from app.models import APIError
from app.session_manager import SessionManager
from app.utils import canonical_json
from app.validation import parse_json_body, validate_event_schema, validate_session_accounts


def create_app() -> FastAPI:
    session_manager = SessionManager()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        await session_manager.shutdown()

    application = FastAPI(
        title="Byte City — Night Watch",
        version="1.0.0",
        lifespan=lifespan,
    )
    application.state.session_manager = session_manager

    @application.get("/health")
    async def health() -> JSONResponse:
        return JSONResponse(status_code=200, content={"status": "ok"})

    @application.post("/decide")
    async def decide(request: Request) -> JSONResponse:
        try:
            raw_body = await request.body()
            event = parse_json_body(raw_body)
            validate_event_schema(event)
            canon = canonical_json(event)

            ev_type = event["type"]
            if ev_type == "SESSION_START":
                status_code, body = await session_manager.handle_session_start(event, canon)
                return JSONResponse(status_code=status_code, content=body)

            session = session_manager.get_session(event["session_id"])
            if session is None:
                raise APIError(400, "UNKNOWN_SESSION", f"Unknown session_id: {event['session_id']}")

            validate_session_accounts(event, session)
            status_code, body = await submit_ordered_event(session, event, canon)
            return JSONResponse(status_code=status_code, content=body)

        except APIError as err:
            return JSONResponse(status_code=err.status_code, content={"error": err.error_code})

    return application


app = create_app()
