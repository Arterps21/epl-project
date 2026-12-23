from datetime import datetime
import logging
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Query, Response, Depends
import psycopg
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from . import store
from .auth import User, require_writer
from .schemas import JobRequest


log = logging.getLogger(__name__)
router = APIRouter(prefix="/saved-analyses", tags=["saved analyses"])


class SavedAnalysisCreate(JobRequest):
    title: str = Field(min_length=1, max_length=120)
    note: str = Field(default="", max_length=2000)

    @field_validator("team", "season", "title", "note")
    @classmethod
    def reject_nul(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("NUL characters are not allowed")
        return value


class SavedAnalysisPatch(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=120)
    note: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def require_changes(self):
        if not self.model_fields_set:
            raise ValueError("Provide title or note")
        for name in self.model_fields_set:
            value = getattr(self, name)
            if value is None or "\x00" in value:
                raise ValueError("Fields must be strings without NUL characters")
        return self


class SavedAnalysisRead(BaseModel):
    id: UUID
    owner_id: str | None = None
    team: str
    season: str
    title: str
    note: str
    created_at: datetime
    updated_at: datetime


def storage_error(exc: psycopg.Error) -> HTTPException:
    log.error("Saved analyses storage error: %s", type(exc).__name__)
    return HTTPException(status_code=503, detail="Saved analyses storage unavailable")


@router.post("", response_model=SavedAnalysisRead, status_code=201)
def create_saved_analysis(request: SavedAnalysisCreate, user: User = Depends(require_writer)):
    try:
        with store.connect() as conn:
            return conn.execute(
                """INSERT INTO saved_analyses(id, team, season, title, note, owner_id)
                   VALUES (%s, %s, %s, %s, %s, %s) RETURNING *""",
                (uuid4(), request.team, request.season, request.title, request.note, user.sub),
            ).fetchone()
    except psycopg.Error as exc:
        raise storage_error(exc) from exc


@router.get("", response_model=list[SavedAnalysisRead])
def list_saved_analyses(limit: int = Query(default=20, ge=1, le=100),
                       offset: int = Query(default=0, ge=0)):
    try:
        with store.connect() as conn:
            return conn.execute(
                """SELECT * FROM saved_analyses ORDER BY created_at DESC, id DESC
                   LIMIT %s OFFSET %s""", (limit, offset),
            ).fetchall()
    except psycopg.Error as exc:
        raise storage_error(exc) from exc


@router.patch("/{analysis_id}", response_model=SavedAnalysisRead)
def update_saved_analysis(analysis_id: UUID, request: SavedAnalysisPatch, user: User = Depends(require_writer)):
    try:
        with store.connect() as conn:
            analysis = conn.execute(
                """UPDATE saved_analyses SET title = COALESCE(%s, title),
                   note = COALESCE(%s, note), updated_at = clock_timestamp()
                   WHERE id = %s AND (%s OR owner_id = %s) RETURNING *""",
                (request.title, request.note, analysis_id, user.is_admin, user.sub),
            ).fetchone()
    except psycopg.Error as exc:
        raise storage_error(exc) from exc
    if analysis is None:
        raise HTTPException(status_code=404, detail="Saved analysis not found")
    return analysis


@router.delete("/{analysis_id}", status_code=204)
def delete_saved_analysis(analysis_id: UUID, user: User = Depends(require_writer)):
    try:
        with store.connect() as conn:
            deleted = conn.execute("DELETE FROM saved_analyses WHERE id = %s AND (%s OR owner_id = %s) RETURNING id",
                                   (analysis_id, user.is_admin, user.sub)).fetchone()
    except psycopg.Error as exc:
        raise storage_error(exc) from exc
    if deleted is None:
        raise HTTPException(status_code=404, detail="Saved analysis not found")
    return Response(status_code=204)
