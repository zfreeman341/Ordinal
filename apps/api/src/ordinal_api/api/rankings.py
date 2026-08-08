from datetime import datetime
from typing import Literal
from urllib.error import HTTPError, URLError

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from ordinal_api.persistence.models import DraftSession
from ordinal_api.services.adp import import_ffc_adp
from ordinal_api.services.projections import import_projection_signals
from ordinal_api.services.recommendations import build_recommendations

router = APIRouter(tags=["rankings"])


class RefreshRequest(BaseModel):
    scoring_format: Literal["standard", "half_ppr", "ppr"]
    team_count: int = Field(ge=4, le=32)


class RefreshResponse(BaseModel):
    source: str
    imported_players: int
    projection_signals: int
    reliability_metrics: int
    fetched_at: datetime


class ProjectionContribution(BaseModel):
    source: str
    implied_points: float
    weight: float


class ProjectionReliability(BaseModel):
    source: str
    weight: float
    sample_size: int
    rank_correlation: float
    mean_absolute_rank_error: float
    evaluated_season: int


class PlayerRecommendation(BaseModel):
    player_id: int
    name: str
    position: str
    nfl_team: str | None
    bye_week: int | None
    adp: float
    sample_size: int | None
    probability_gone: float
    draft_value: float
    tier_gap: float
    score: float
    pick_score: float
    reason: str
    projected_points: float | None = None
    replacement_points: float | None = None
    vorp: float | None = None
    confidence: float | None = None
    source_count: int = 0
    source_contributions: list[ProjectionContribution] = Field(default_factory=list)


class RecommendationBoard(BaseModel):
    source: str
    data_as_of: datetime
    methodology: str
    current_pick: int
    current_team_slot: int
    is_user_turn: bool
    draft_complete: bool
    next_user_pick: int
    availability_target_pick: int
    projection_mode: bool = False
    source_reliability: list[ProjectionReliability] = Field(default_factory=list)
    recommendations: list[PlayerRecommendation]
    pick_targets: list[PlayerRecommendation]


@router.post("/rankings/refresh", response_model=RefreshResponse)
def refresh_rankings(payload: RefreshRequest, request: Request) -> RefreshResponse:
    try:
        with request.app.state.database.session() as session:
            imported, fetched_at = import_ffc_adp(
                session,
                payload.scoring_format,
                payload.team_count,
            )
            projection_result = import_projection_signals(
                session,
                payload.scoring_format,
                payload.team_count,
            )
            session.commit()
    except (HTTPError, URLError, TimeoutError) as error:
        raise HTTPException(
            status_code=502,
            detail="Unable to refresh the public ADP source",
        ) from error

    return RefreshResponse(
        source="FFC + ESPN experimental projections + official MFL ADP",
        imported_players=imported,
        projection_signals=projection_result.signal_count,
        reliability_metrics=projection_result.reliability_count,
        fetched_at=max(fetched_at, projection_result.fetched_at),
    )


@router.get(
    "/drafts/{draft_id}/recommendations",
    response_model=RecommendationBoard,
)
def get_recommendations(draft_id: int, request: Request) -> dict:
    with request.app.state.database.session() as session:
        draft = session.scalar(
            select(DraftSession)
            .where(DraftSession.id == draft_id)
            .options(selectinload(DraftSession.picks))
        )
        if draft is None:
            raise HTTPException(status_code=404, detail="Draft session not found")

        board = build_recommendations(session, draft)
        if board is None:
            raise HTTPException(
                status_code=409,
                detail="Refresh rankings for this league configuration first",
            )
        return board
