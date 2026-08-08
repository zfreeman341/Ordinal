from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from ordinal_api.persistence.models import DraftPick, DraftSession
from ordinal_api.services.simulation import simulate_to_user_pick

router = APIRouter(prefix="/drafts", tags=["drafts"])

Platform = Literal["manual", "yahoo", "espn"]
ScoringFormat = Literal["standard", "half_ppr", "ppr"]
Position = Literal["QB", "RB", "WR", "TE", "K", "DST"]


class RosterConfig(BaseModel):
    qb: int = Field(default=1, ge=0, le=4)
    rb: int = Field(default=2, ge=0, le=8)
    wr: int = Field(default=2, ge=0, le=8)
    te: int = Field(default=1, ge=0, le=4)
    flex: int = Field(default=1, ge=0, le=4)
    dst: int = Field(default=1, ge=0, le=4)
    k: int = Field(default=1, ge=0, le=4)
    bench: int = Field(default=6, ge=0, le=20)


class DraftCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    platform: Platform
    team_count: int = Field(ge=4, le=32)
    draft_position: int = Field(ge=1)
    scoring_preset: Literal["espn"] = "espn"
    scoring_format: ScoringFormat
    roster_config: RosterConfig = Field(default_factory=RosterConfig)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def validate_draft_position(self) -> "DraftCreate":
        if self.draft_position > self.team_count:
            raise ValueError("Draft position cannot exceed team count")
        return self


class PickCreate(BaseModel):
    player_name: str = Field(min_length=1, max_length=100)
    position: Position | None = None

    @field_validator("player_name")
    @classmethod
    def normalize_player_name(cls, value: str) -> str:
        return value.strip()


class DraftPositionUpdate(BaseModel):
    draft_position: int = Field(ge=1)


class SimulationRequest(BaseModel):
    source: Literal["espn", "yahoo_proxy"] = "espn"


class PickResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    pick_number: int
    player_name: str
    position: str | None
    source: str
    created_at: datetime


class DraftResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    platform: str
    team_count: int
    draft_position: int
    scoring_preset: str
    scoring_format: str
    roster_config: dict[str, int]
    created_at: datetime
    picks: list[PickResponse]


class SimulationResponse(BaseModel):
    simulated_picks: int
    source_description: str
    draft: DraftResponse


def get_draft_or_404(request: Request, draft_id: int) -> DraftSession:
    with request.app.state.database.session() as session:
        draft = session.scalar(
            select(DraftSession)
            .where(DraftSession.id == draft_id)
            .options(selectinload(DraftSession.picks))
        )
        if draft is None:
            raise HTTPException(status_code=404, detail="Draft session not found")
        session.expunge(draft)
        return draft


@router.get("", response_model=list[DraftResponse])
def list_drafts(request: Request) -> list[DraftSession]:
    with request.app.state.database.session() as session:
        drafts = session.scalars(
            select(DraftSession)
            .options(selectinload(DraftSession.picks))
            .order_by(DraftSession.created_at.desc())
        ).all()
        session.expunge_all()
        return list(drafts)


@router.post("", response_model=DraftResponse, status_code=status.HTTP_201_CREATED)
def create_draft(payload: DraftCreate, request: Request) -> DraftSession:
    with request.app.state.database.session() as session:
        draft = DraftSession(**payload.model_dump())
        session.add(draft)
        session.commit()
        draft_id = draft.id

    return get_draft_or_404(request, draft_id)


@router.get("/{draft_id}", response_model=DraftResponse)
def get_draft(draft_id: int, request: Request) -> DraftSession:
    return get_draft_or_404(request, draft_id)


@router.patch("/{draft_id}/position", response_model=DraftResponse)
def update_draft_position(
    draft_id: int,
    payload: DraftPositionUpdate,
    request: Request,
) -> DraftSession:
    with request.app.state.database.session() as session:
        draft = session.get(DraftSession, draft_id)
        if draft is None:
            raise HTTPException(status_code=404, detail="Draft session not found")
        if payload.draft_position > draft.team_count:
            raise HTTPException(
                status_code=422,
                detail="Draft position cannot exceed team count",
            )

        draft.draft_position = payload.draft_position
        session.commit()

    return get_draft_or_404(request, draft_id)


@router.delete("/{draft_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_draft(draft_id: int, request: Request) -> Response:
    with request.app.state.database.session() as session:
        draft = session.get(DraftSession, draft_id)
        if draft is None:
            raise HTTPException(status_code=404, detail="Draft session not found")

        session.delete(draft)
        session.commit()
        return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{draft_id}/picks",
    response_model=DraftResponse,
    status_code=status.HTTP_201_CREATED,
)
def record_pick(draft_id: int, payload: PickCreate, request: Request) -> DraftSession:
    with request.app.state.database.session() as session:
        draft = session.get(DraftSession, draft_id)
        if draft is None:
            raise HTTPException(status_code=404, detail="Draft session not found")

        latest_pick = session.scalar(
            select(func.max(DraftPick.pick_number)).where(DraftPick.draft_session_id == draft_id)
        )
        total_draft_picks = sum(draft.roster_config.values()) * draft.team_count
        if (latest_pick or 0) >= total_draft_picks:
            raise HTTPException(status_code=409, detail="The draft is complete")

        pick = DraftPick(
            draft_session_id=draft_id,
            pick_number=(latest_pick or 0) + 1,
            **payload.model_dump(),
        )
        session.add(pick)
        session.commit()

    return get_draft_or_404(request, draft_id)


@router.delete("/{draft_id}/picks/latest", status_code=status.HTTP_204_NO_CONTENT)
def undo_latest_pick(draft_id: int, request: Request) -> Response:
    with request.app.state.database.session() as session:
        draft_exists = session.scalar(select(DraftSession.id).where(DraftSession.id == draft_id))
        if draft_exists is None:
            raise HTTPException(status_code=404, detail="Draft session not found")

        latest_pick = session.scalar(
            select(DraftPick)
            .where(DraftPick.draft_session_id == draft_id)
            .order_by(DraftPick.pick_number.desc())
            .limit(1)
        )
        if latest_pick is None:
            raise HTTPException(status_code=409, detail="Draft session has no picks")

        session.delete(latest_pick)
        session.commit()
        return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{draft_id}/simulate-to-my-pick", response_model=SimulationResponse)
def simulate_to_my_pick(
    draft_id: int,
    payload: SimulationRequest,
    request: Request,
) -> SimulationResponse:
    with request.app.state.database.session() as session:
        draft = session.scalar(
            select(DraftSession)
            .where(DraftSession.id == draft_id)
            .options(selectinload(DraftSession.picks))
        )
        if draft is None:
            raise HTTPException(status_code=404, detail="Draft session not found")

        try:
            simulated_picks = simulate_to_user_pick(session, draft, payload.source)
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except OSError as error:
            raise HTTPException(
                status_code=502,
                detail="Could not load the simulation ranking source",
            ) from error

    source_description = (
        "Live ESPN default order"
        if payload.source == "espn"
        else "Yahoo market proxy using imported ADP"
    )
    return SimulationResponse(
        simulated_picks=simulated_picks,
        source_description=source_description,
        draft=DraftResponse.model_validate(get_draft_or_404(request, draft_id)),
    )
