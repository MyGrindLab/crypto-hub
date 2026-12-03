"""AI portfolio opinion endpoints (`/api/ai/*`). Each user stores their own OpenAI key.

OpenAI problems never map to 401: the frontend signs the user out on a 401.
Logs carry only user id, model, status, latency and token counts: never the key, prompt or answer.
"""

import logging
import math
import os
import re
import time
from collections.abc import Callable
from typing import Annotated, Any

from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from app import advisor, db, security
from app.db import AiKey, AuthAttempt, User

log = logging.getLogger("app.ai")

DEFAULT_MODEL = "gpt-6.2-sol"
KEY_PATTERN = re.compile(r"^sk-\S{16,250}$")
# Opinions per user, counted in auth_attempts (shared by API workers; the worker prunes them).
COOLDOWN_MS = 20 * 1000
HOUR_MS = 3600 * 1000
MAX_PER_HOUR = 20


def model() -> str:
    return os.environ.get("OPENAI_MODEL", DEFAULT_MODEL)


BAD_KEY = "That doesn't look like an OpenAI API key (sk-...)"


def _api_key(body: Any) -> str:
    """The `api_key` of a raw JSON body, checked by hand: pydantic's 422 would echo the input
    (the key) for a wrong type, a missing field or a bad pattern. Every failure is one fixed 422."""
    key = body.get("api_key") if isinstance(body, dict) else None
    key = key.strip() if isinstance(key, str) else ""
    if not KEY_PATTERN.fullmatch(key):
        raise HTTPException(422, BAD_KEY)
    return key


class OpinionIn(BaseModel):
    question: str | None = Field(default=None, max_length=500)


# --- helpers ---------------------------------------------------------------------


def _key_info(row: AiKey | None) -> dict:
    return {
        "configured": row is not None,
        "key_hint": row.key_hint if row else None,
        "model": model(),
        "created_at": row.created_at if row else None,
    }


def _stored_key(user_id: int) -> str | None:
    with db.SessionLocal() as s:
        row = s.get(AiKey, user_id)
    if row is None:
        return None
    try:
        return security.decrypt(row.api_key)
    except InvalidToken:  # APP_SECRET changed since it was stored: the user must re-enter it
        log.warning("ai key of user %s can't be decrypted", user_id)
        return None


def _rate_limit(user_id: int) -> None:
    """Insert first, then count (so concurrent requests can't both pass). A request refused here
    removes its own row, so hammering the button doesn't extend the wait; calls that reach
    OpenAI count whether or not they succeed."""
    key = f"ai-opinion:{user_id}"
    with db.SessionLocal() as s, s.begin():
        attempt = AuthAttempt(key=key)
        s.add(attempt)
        s.flush()
        attempt_id = attempt.id
    now = db.now_ms()
    with db.SessionLocal() as s, s.begin():

        def times(window_ms: int) -> list[int]:
            return list(
                s.scalars(
                    select(AuthAttempt.at)
                    .where(
                        AuthAttempt.key == key,
                        AuthAttempt.at >= now - window_ms,
                        AuthAttempt.id != attempt_id,
                    )
                    .order_by(AuthAttempt.at)
                )
            )

        recent, hourly = times(COOLDOWN_MS), times(HOUR_MS)
        wait_ms = 0
        if recent:
            wait_ms = recent[-1] + COOLDOWN_MS - now
        if len(hourly) >= MAX_PER_HOUR:
            # The oldest one that must expire before this one fits in the hour.
            wait_ms = max(wait_ms, hourly[len(hourly) - MAX_PER_HOUR] + HOUR_MS - now)
        if wait_ms > 0:
            s.execute(delete(AuthAttempt).where(AuthAttempt.id == attempt_id))
    if wait_ms > 0:
        retry = max(1, math.ceil(wait_ms / 1000))
        raise HTTPException(
            429,
            f"Please wait {retry} s before asking again",
            headers={"Retry-After": str(retry)},
        )


# --- router ----------------------------------------------------------------------


def router(current_user_dep: Callable[..., User]) -> APIRouter:
    r = APIRouter(prefix="/api/ai")
    CurrentUser = Annotated[User, Depends(current_user_dep)]

    @r.get("/key")
    def get_key(user: CurrentUser) -> dict:
        with db.SessionLocal() as s:
            return _key_info(s.get(AiKey, user.id))

    @r.put("/key")
    def save_key(user: CurrentUser, body: Annotated[Any, Body()] = None) -> dict:
        """Checks the key with one `GET /models`, then stores it encrypted. Body: {api_key}."""
        key = _api_key(body)
        try:
            models = advisor.list_models(key)
        except advisor.KeyRejected as exc:
            raise HTTPException(400, "OpenAI rejected the key") from exc
        except advisor.RateLimited as exc:
            raise HTTPException(429, str(exc)) from exc
        except advisor.OpenAIError as exc:  # 5xx, network, timeout
            log.warning("ai key check for user %s failed: %s", user.id, type(exc).__name__)
            raise HTTPException(502, "Couldn't reach OpenAI to check the key; try again") from exc
        with db.SessionLocal() as s, s.begin():
            row = s.merge(
                AiKey(
                    user_id=user.id,
                    api_key=security.encrypt(key),
                    key_hint=key[-4:],
                    created_at=db.now_ms(),
                )
            )
            info = _key_info(row)
        log.info("ai key saved for user %s", user.id)
        return {**info, "model_available": model() in models}

    @r.delete("/key")
    def delete_key(user: CurrentUser) -> dict:
        with db.SessionLocal() as s, s.begin():
            s.execute(delete(AiKey).where(AiKey.user_id == user.id))
        return {"ok": True}

    @r.get("/summary")
    def summary(user: CurrentUser) -> dict:
        return advisor.build_summary(user.id)

    @r.post("/opinion")
    def opinion(body: OpinionIn, user: CurrentUser) -> dict:
        key = _stored_key(user.id)
        if key is None:
            raise HTTPException(409, "Add your OpenAI API key in Settings")
        data = advisor.build_summary(user.id)
        if not data["holdings"]:
            raise HTTPException(409, "Nothing to analyze yet")
        _rate_limit(user.id)
        m = model()
        started = time.monotonic()
        status = 500  # until known otherwise
        result: dict[str, Any] | None = None
        try:
            result = advisor.ask(
                key, m, advisor.SYSTEM_PROMPT, advisor.build_input(data, body.question)
            )
            status = 200
        except advisor.KeyRejected as exc:
            status = 400
            raise HTTPException(
                400, "OpenAI rejected the stored key; replace it in Settings"
            ) from exc
        except advisor.RateLimited as exc:
            status = 429
            raise HTTPException(429, str(exc)[:300]) from exc
        except advisor.ModelUnavailable as exc:
            status = 502
            raise HTTPException(502, f"Model {m} unavailable for this key") from exc
        except advisor.Timeout as exc:
            status = 504
            raise HTTPException(504, "OpenAI took too long; try again") from exc
        except advisor.EmptyAnswer as exc:
            status = 502
            raise HTTPException(502, "OpenAI returned an empty answer; try again") from exc
        except advisor.OpenAIError as exc:
            status = 502
            raise HTTPException(502, "OpenAI is unavailable right now; try again") from exc
        finally:
            usage = (result or {}).get("usage") or {}
            log.info(
                "ai opinion user=%s model=%s status=%s latency_ms=%d input_tokens=%s "
                "output_tokens=%s",
                user.id,
                m,
                status,
                (time.monotonic() - started) * 1000,
                usage.get("input_tokens"),
                usage.get("output_tokens"),
            )
        return {
            "answer_markdown": result["answer_markdown"],
            "model": m,
            "generated_at": db.now_ms(),
            "usage": result["usage"],
            "truncated": result["truncated"],
        }

    return r
