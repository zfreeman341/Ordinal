from datetime import UTC, datetime

from sqlalchemy import JSON, CheckConstraint, Float, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


def default_roster_config() -> dict[str, int]:
    return {
        "qb": 1,
        "rb": 2,
        "wr": 2,
        "te": 1,
        "flex": 1,
        "dst": 1,
        "k": 1,
        "bench": 6,
    }


class DraftSession(Base):
    __tablename__ = "draft_sessions"
    __table_args__ = (
        CheckConstraint("team_count >= 4 AND team_count <= 32", name="valid_team_count"),
        CheckConstraint(
            "draft_position >= 1 AND draft_position <= team_count",
            name="valid_draft_position",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    platform: Mapped[str] = mapped_column(String(20))
    team_count: Mapped[int]
    draft_position: Mapped[int] = mapped_column(default=1, server_default="1")
    scoring_preset: Mapped[str] = mapped_column(
        String(20),
        default="espn",
        server_default="espn",
    )
    scoring_format: Mapped[str] = mapped_column(String(20))
    roster_config: Mapped[dict[str, int]] = mapped_column(
        JSON,
        default=default_roster_config,
        server_default='{"qb":1,"rb":2,"wr":2,"te":1,"flex":1,"dst":1,"k":1,"bench":6}',
    )
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))
    picks: Mapped[list["DraftPick"]] = relationship(
        back_populates="draft_session",
        cascade="all, delete-orphan",
        order_by="DraftPick.pick_number",
    )


class DraftPick(Base):
    __tablename__ = "draft_picks"
    __table_args__ = (
        UniqueConstraint("draft_session_id", "pick_number", name="unique_pick_number"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    draft_session_id: Mapped[int] = mapped_column(
        ForeignKey("draft_sessions.id", ondelete="CASCADE"),
        index=True,
    )
    pick_number: Mapped[int]
    player_name: Mapped[str] = mapped_column(String(100))
    position: Mapped[str | None] = mapped_column(String(10))
    source: Mapped[str] = mapped_column(String(30), default="manual")
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))
    draft_session: Mapped[DraftSession] = relationship(back_populates="picks")


class Player(Base):
    __tablename__ = "players"
    __table_args__ = (UniqueConstraint("source", "external_id", name="unique_player_source_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(30))
    external_id: Mapped[str] = mapped_column(String(50))
    name: Mapped[str] = mapped_column(String(100), index=True)
    position: Mapped[str] = mapped_column(String(10), index=True)
    nfl_team: Mapped[str | None] = mapped_column(String(10))
    bye_week: Mapped[int | None]
    adp_snapshots: Mapped[list["AdpSnapshot"]] = relationship(
        back_populates="player",
        cascade="all, delete-orphan",
    )
    projection_signals: Mapped[list["ProjectionSignal"]] = relationship(
        back_populates="player",
        cascade="all, delete-orphan",
    )


class AdpSnapshot(Base):
    __tablename__ = "adp_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "player_id",
            "scoring_format",
            "team_count",
            "fetched_at",
            name="unique_player_adp_snapshot",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    player_id: Mapped[int] = mapped_column(
        ForeignKey("players.id", ondelete="CASCADE"),
        index=True,
    )
    scoring_format: Mapped[str] = mapped_column(String(20), index=True)
    team_count: Mapped[int] = mapped_column(index=True)
    adp: Mapped[float] = mapped_column(Float)
    high_pick: Mapped[int | None]
    low_pick: Mapped[int | None]
    standard_deviation: Mapped[float | None] = mapped_column(Float)
    sample_size: Mapped[int | None]
    fetched_at: Mapped[datetime] = mapped_column(index=True)
    player: Mapped[Player] = relationship(back_populates="adp_snapshots")


class ProjectionSignal(Base):
    """A source-specific input retained for reproducible projection consensus."""

    __tablename__ = "projection_signals"
    __table_args__ = (
        UniqueConstraint(
            "player_id",
            "source",
            "season",
            "scoring_format",
            "team_count",
            "fetched_at",
            name="unique_projection_signal",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    player_id: Mapped[int] = mapped_column(
        ForeignKey("players.id", ondelete="CASCADE"),
        index=True,
    )
    source: Mapped[str] = mapped_column(String(30), index=True)
    season: Mapped[int] = mapped_column(index=True)
    scoring_format: Mapped[str] = mapped_column(String(20), index=True)
    team_count: Mapped[int] = mapped_column(index=True)
    projected_points: Mapped[float | None] = mapped_column(Float)
    source_rank: Mapped[float | None] = mapped_column(Float)
    source_adp: Mapped[float | None] = mapped_column(Float)
    fetched_at: Mapped[datetime] = mapped_column(index=True)
    player: Mapped[Player] = relationship(back_populates="projection_signals")


class SourceReliability(Base):
    """Historical evidence for a source, not a guarantee of future accuracy."""

    __tablename__ = "source_reliability"
    __table_args__ = (
        UniqueConstraint(
            "source",
            "evaluated_season",
            "scoring_format",
            name="unique_source_reliability",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(30), index=True)
    evaluated_season: Mapped[int] = mapped_column(index=True)
    scoring_format: Mapped[str] = mapped_column(String(20), index=True)
    sample_size: Mapped[int]
    rank_correlation: Mapped[float] = mapped_column(Float)
    mean_absolute_rank_error: Mapped[float] = mapped_column(Float)
    normalized_weight: Mapped[float] = mapped_column(Float)
    evaluated_at: Mapped[datetime] = mapped_column(index=True)
