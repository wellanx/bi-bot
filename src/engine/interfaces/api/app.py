"""Thin FastAPI application factory and Mini App static mount (T-08.1, T-08.6).

Delegates all business logic and authorization to ApiFacade so the entire API
surface is testable with or without FastAPI installed in the environment.
"""

from __future__ import annotations

import io
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import UUID

from engine.interfaces.api.service import ApiError, ApiFacade

try:  # Keep Request/Response in module globals for FastAPI annotation resolution
    from fastapi import FastAPI, Header, HTTPException, Request
    from fastapi.responses import PlainTextResponse, Response
    from fastapi.staticfiles import StaticFiles
except ImportError:  # pragma: no cover - optional in stdlib-only test runtime
    FastAPI = Any  # type: ignore[misc, assignment]
    Header = Any  # type: ignore[misc, assignment]
    HTTPException = Exception  # type: ignore[misc, assignment]
    Request = Any  # type: ignore[misc, assignment]
    PlainTextResponse = Any  # type: ignore[misc, assignment]
    Response = Any  # type: ignore[misc, assignment]
    StaticFiles = Any  # type: ignore[misc, assignment]

WEB_ASSETS_DIR = Path(__file__).resolve().parent.parent / "web"


def create_fastapi_app(
    facade: ApiFacade,
    webhook_handler: Callable[[dict[str, Any]], Any] | None = None,
) -> Any:
    """Build a FastAPI application wired to ApiFacade and static Mini App assets."""
    if FastAPI is Any:
        raise ImportError("fastapi is required to build the ASGI application")

    app = FastAPI(
        title="adaptive training engine api",
        version="1.0.0",
        docs_url=None,
        redoc_url=None,
    )

    def _call(fn: Callable[[], Any]) -> Any:
        try:
            return fn()
        except ApiError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/api/v1/auth/telegram")
    def auth_telegram(body: dict[str, Any]) -> dict[str, Any]:
        init_data = str(body.get("init_data", ""))
        return _call(lambda: facade.authenticate_telegram_webapp(init_data))

    @app.get("/api/v1/dashboard")
    def get_dashboard(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        return _call(lambda: facade.get_dashboard(facade.require_athlete_id(authorization)))

    @app.post("/api/v1/profile")
    def upsert_profile(
        body: dict[str, Any], authorization: str | None = Header(default=None)
    ) -> dict[str, Any]:
        return _call(
            lambda: facade.upsert_profile(facade.require_athlete_id(authorization), body)
        )

    @app.patch("/api/v1/profile")
    def patch_profile(
        body: dict[str, Any], authorization: str | None = Header(default=None)
    ) -> dict[str, Any]:
        return _call(
            lambda: facade.patch_profile(facade.require_athlete_id(authorization), body)
        )

    @app.post("/api/v1/workouts/sets")
    def log_workout_set(
        body: dict[str, Any], authorization: str | None = Header(default=None)
    ) -> dict[str, Any]:
        return _call(
            lambda: facade.log_workout_set(facade.require_athlete_id(authorization), body)
        )

    @app.delete("/api/v1/workouts/sets/{set_id}")
    def delete_workout_set(
        set_id: UUID, authorization: str | None = Header(default=None)
    ) -> dict[str, Any]:
        return _call(
            lambda: facade.delete_workout_set(facade.require_athlete_id(authorization), set_id)
        )

    @app.post("/api/v1/workouts/repeat-last")
    def repeat_last_workout(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        return _call(
            lambda: facade.repeat_last_workout(facade.require_athlete_id(authorization))
        )

    @app.post("/api/v1/program/generate")
    def generate_program(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        return _call(
            lambda: facade.generate_training_program(facade.require_athlete_id(authorization))
        )

    @app.put("/api/v1/program")
    def save_program(
        body: dict[str, Any], authorization: str | None = Header(default=None)
    ) -> dict[str, Any]:
        return _call(
            lambda: facade.save_training_program(facade.require_athlete_id(authorization), body)
        )

    @app.post("/api/v1/nutrition")
    def log_nutrition(
        body: dict[str, Any], authorization: str | None = Header(default=None)
    ) -> dict[str, Any]:
        return _call(
            lambda: facade.log_nutrition_and_weight(facade.require_athlete_id(authorization), body)
        )

    @app.post("/api/v1/recovery/checkin")
    def log_recovery_checkin(
        body: dict[str, Any], authorization: str | None = Header(default=None)
    ) -> dict[str, Any]:
        return _call(
            lambda: facade.log_recovery_checkin(facade.require_athlete_id(authorization), body)
        )

    @app.put("/api/v1/recovery/reminder")
    def update_checkin_reminder(
        body: dict[str, Any], authorization: str | None = Header(default=None)
    ) -> dict[str, Any]:
        return _call(
            lambda: facade.update_checkin_reminder(facade.require_athlete_id(authorization), body)
        )

    @app.post("/api/v1/reds/screening")
    def log_reds_screening(
        body: dict[str, Any], authorization: str | None = Header(default=None)
    ) -> dict[str, Any]:
        return _call(
            lambda: facade.log_reds_screening(facade.require_athlete_id(authorization), body)
        )

    @app.post("/api/v1/proposals/{proposal_id}/decide")
    def decide_proposal(
        proposal_id: UUID,
        body: dict[str, Any],
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        accept = bool(body.get("accept", False))
        return _call(
            lambda: facade.decide_proposal(
                facade.require_athlete_id(authorization), proposal_id, accept
            )
        )

    @app.post("/api/v1/outliers/{table_name}/{obs_id}/resolve")
    def resolve_outlier(
        table_name: str,
        obs_id: UUID,
        body: dict[str, Any],
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        confirm_as_real = bool(body.get("confirm_as_real", False))
        return _call(
            lambda: facade.resolve_outlier(
                facade.require_athlete_id(authorization), table_name, obs_id, confirm_as_real
            )
        )

    @app.get("/api/v1/privacy/export.json")
    def export_json(authorization: str | None = Header(default=None)) -> Response:
        content = _call(lambda: facade.export_json(facade.require_athlete_id(authorization)))
        return PlainTextResponse(
            content=content,
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="athlete_export.json"'},
        )

    @app.get("/api/v1/privacy/export.csv")
    def export_csv(authorization: str | None = Header(default=None)) -> Response:
        tables = _call(lambda: facade.export_csv_tables(facade.require_athlete_id(authorization)))
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for filename, csv_text in tables.items():
                zf.writestr(filename, csv_text)
        return Response(
            content=buf.getvalue(),
            media_type="application/zip",
            headers={"Content-Disposition": 'attachment; filename="athlete_export_csv.zip"'},
        )

    @app.delete("/api/v1/privacy/account")
    def hard_delete_account(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        return _call(
            lambda: facade.hard_delete_account(facade.require_athlete_id(authorization))
        )

    @app.post("/api/v1/telegram/webhook")
    async def telegram_webhook(
        request: Request,
        x_telegram_bot_api_secret_token: str | None = Header(default=None),
    ) -> dict[str, str]:
        _call(lambda: facade.verify_telegram_webhook(x_telegram_bot_api_secret_token))
        if webhook_handler is not None:
            update_payload = await request.json()
            result = webhook_handler(update_payload)
            if hasattr(result, "__await__"):
                await result
        return {"status": "ok"}

    if WEB_ASSETS_DIR.is_dir():
        app.mount("/", StaticFiles(directory=str(WEB_ASSETS_DIR), html=True), name="webapp")

    return app
