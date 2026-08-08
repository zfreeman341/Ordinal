"""Projection-source ingestion, historical reliability, and pure consensus helpers.

ESPN's public fantasy feed is experimental and undocumented. Its 2025 historical
rank correlation is useful evidence when weighting 2026 inputs, but it does not
guarantee future projection accuracy.
"""

import json
import math
import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ordinal_api.persistence.models import (
    AdpSnapshot,
    Player,
    ProjectionSignal,
    SourceReliability,
)

CURRENT_SEASON = 2026
EVALUATION_SEASON = 2025
ESPN_SOURCE = "espn"
FFC_SOURCE = "ffc"
MFL_SOURCE = "mfl"
SOURCES = (ESPN_SOURCE, FFC_SOURCE, MFL_SOURCE)
ESPN_POSITION_IDS = {1: "QB", 2: "RB", 3: "WR", 4: "TE", 5: "K", 16: "DST"}
_SUFFIX_RE = re.compile(r"\b(jr|sr|ii|iii|iv|v)\b")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


@dataclass(frozen=True)
class ProjectionImportResult:
    signal_count: int
    reliability_count: int
    fetched_at: datetime


def normalize_player_name(name: str) -> str:
    """Return a stable cross-source player key without claiming identity certainty."""

    if "," in name:
        family_name, given_name = name.split(",", maxsplit=1)
        name = f"{given_name} {family_name}"
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    lowered = _SUFFIX_RE.sub("", ascii_name.casefold())
    return _NON_ALNUM_RE.sub(" ", lowered).strip()


def spearman_rank_correlation(left: Sequence[float], right: Sequence[float]) -> float:
    """Compute Spearman's rho, including average ranks for ties, without scipy."""

    if len(left) != len(right):
        raise ValueError("Rank vectors must have equal lengths")
    if len(left) < 2:
        return 0.0

    def ranked(values: Sequence[float]) -> list[float]:
        order = sorted(range(len(values)), key=values.__getitem__)
        result = [0.0] * len(values)
        cursor = 0
        while cursor < len(order):
            end = cursor + 1
            while end < len(order) and values[order[end]] == values[order[cursor]]:
                end += 1
            average_rank = (cursor + 1 + end) / 2
            for index in order[cursor:end]:
                result[index] = average_rank
            cursor = end
        return result

    left_ranks = ranked(left)
    right_ranks = ranked(right)
    left_mean = sum(left_ranks) / len(left_ranks)
    right_mean = sum(right_ranks) / len(right_ranks)
    covariance = sum(
        (left_value - left_mean) * (right_value - right_mean)
        for left_value, right_value in zip(left_ranks, right_ranks, strict=True)
    )
    left_variance = sum((value - left_mean) ** 2 for value in left_ranks)
    right_variance = sum((value - right_mean) ** 2 for value in right_ranks)
    denominator = math.sqrt(left_variance * right_variance)
    return covariance / denominator if denominator else 0.0


def evaluate_source_ranking(
    source_order: Sequence[str],
    actual_points: Mapping[str, float],
) -> tuple[int, float, float]:
    """Compare a preseason order with actual finish ranks on their common players."""

    deduplicated = list(dict.fromkeys(normalize_player_name(name) for name in source_order))
    common = [name for name in deduplicated if name in actual_points]
    if len(common) < 2:
        return len(common), 0.0, 0.0

    source_ranks = {name: rank for rank, name in enumerate(common, start=1)}
    actual_order = sorted(common, key=lambda name: actual_points[name], reverse=True)
    actual_ranks = {name: rank for rank, name in enumerate(actual_order, start=1)}
    names = sorted(common)
    source_vector = [float(source_ranks[name]) for name in names]
    actual_vector = [float(actual_ranks[name]) for name in names]
    correlation = spearman_rank_correlation(source_vector, actual_vector)
    mean_error = sum(abs(source_ranks[name] - actual_ranks[name]) for name in names) / len(names)
    return len(names), correlation, mean_error


def evaluate_source_ranking_by_position(
    source_order: Sequence[str],
    actual_points: Mapping[str, float],
    positions: Mapping[str, str],
) -> tuple[int, float, float]:
    """Evaluate rankings within positions so QB point scales do not distort RB/WR evidence."""

    normalized_order = [normalize_player_name(name) for name in source_order]
    evaluations = []
    for position in sorted(set(positions.values())):
        positional_order = [
            name for name in normalized_order if positions.get(name) == position
        ]
        positional_actual = {
            name: points
            for name, points in actual_points.items()
            if positions.get(name) == position
        }
        sample_size, correlation, mean_error = evaluate_source_ranking(
            positional_order,
            positional_actual,
        )
        if sample_size >= 2:
            evaluations.append((sample_size, correlation, mean_error))

    total_sample = sum(sample_size for sample_size, _, _ in evaluations)
    if total_sample == 0:
        return 0, 0.0, 0.0
    correlation = sum(
        sample_size * value for sample_size, value, _ in evaluations
    ) / total_sample
    mean_error = sum(
        sample_size * value for sample_size, _, value in evaluations
    ) / total_sample
    return total_sample, correlation, mean_error


def normalize_reliability_scores(
    evaluations: Mapping[str, tuple[int, float, float]],
) -> dict[str, float]:
    """Normalize positive evidence scores derived from rho and relative rank error."""

    raw_scores = {
        source: max(correlation, 0.0) / (1.0 + mean_error / max(sample_size, 1))
        for source, (sample_size, correlation, mean_error) in evaluations.items()
    }
    total = sum(raw_scores.values())
    return {source: score / total if total else 0.0 for source, score in raw_scores.items()}


def compute_consensus_projected_points(
    signals: Iterable[Mapping[str, Any]],
    source_weights: Mapping[str, float],
) -> list[dict[str, Any]]:
    """Build an accuracy-weighted board from source signals.

    ADP-only orders are projected onto ESPN's position-specific points curves.
    ESPN projection and rank remain one correlated source family and therefore
    contribute at most once per player.
    """

    rows = [dict(signal) for signal in signals]
    espn_curves: dict[str, list[float]] = defaultdict(list)
    for row in rows:
        points = row.get("projected_points")
        if row.get("source") == ESPN_SOURCE and isinstance(points, (int, float)):
            espn_curves[str(row["position"])].append(float(points))
    for curve in espn_curves.values():
        curve.sort(reverse=True)

    implied_points: dict[tuple[str, str], float] = {}
    for source in {str(row["source"]) for row in rows}:
        source_rows = [row for row in rows if row["source"] == source]
        for position in {str(row["position"]) for row in source_rows}:
            positional_rows = [row for row in source_rows if row["position"] == position]
            positional_rows.sort(
                key=lambda row: (
                    row.get("source_adp")
                    if isinstance(row.get("source_adp"), (int, float))
                    else row.get("source_rank", math.inf)
                )
            )
            curve = espn_curves.get(position, [])
            for index, row in enumerate(positional_rows):
                points = row.get("projected_points")
                if isinstance(points, (int, float)):
                    implied = float(points)
                elif curve:
                    implied = curve[min(index, len(curve) - 1)]
                else:
                    continue
                implied_points[(source, normalize_player_name(str(row["name"])))] = implied

    player_rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        player_rows[normalize_player_name(str(row["name"]))].append(row)

    board = []
    for normalized_name, matching_rows in player_rows.items():
        contributions = []
        seen_sources: set[str] = set()
        for row in matching_rows:
            source = str(row["source"])
            if source in seen_sources:
                continue
            seen_sources.add(source)
            points = implied_points.get((source, normalized_name))
            weight = max(float(source_weights.get(source, 0.0)), 0.0)
            if points is None or weight <= 0:
                continue
            contributions.append({"source": source, "implied_points": points, "weight": weight})
        if not contributions:
            continue
        contribution_weight = sum(item["weight"] for item in contributions)
        projected_points = (
            sum(item["implied_points"] * item["weight"] for item in contributions)
            / contribution_weight
        )
        disagreement = math.sqrt(
            sum(
                item["weight"] * (item["implied_points"] - projected_points) ** 2
                for item in contributions
            )
            / contribution_weight
        )
        source_coverage = min(contribution_weight, 1.0)
        confidence = source_coverage * max(
            0.0,
            1.0 - disagreement / max(abs(projected_points), 1.0),
        )
        representative = matching_rows[0]
        board.append(
            {
                "normalized_name": normalized_name,
                "name": representative["name"],
                "position": representative["position"],
                "projected_points": projected_points,
                "source_count": len(contributions),
                "confidence": confidence,
                "disagreement": disagreement,
                "source_contributions": contributions,
            }
        )
    return sorted(board, key=lambda row: row["projected_points"], reverse=True)


def load_latest_projection_consensus(
    session: Session,
    scoring_format: str,
    team_count: int,
    season: int = CURRENT_SEASON,
) -> dict[str, Any] | None:
    """Load one coherent latest signal basket and its latest historical source weights."""

    latest_signal_at = session.scalar(
        select(func.max(ProjectionSignal.fetched_at)).where(
            ProjectionSignal.season == season,
            ProjectionSignal.scoring_format == scoring_format,
            ProjectionSignal.team_count == team_count,
        )
    )
    if latest_signal_at is None:
        return None

    signal_rows = session.execute(
        select(ProjectionSignal, Player)
        .join(Player, Player.id == ProjectionSignal.player_id)
        .where(
            ProjectionSignal.season == season,
            ProjectionSignal.scoring_format == scoring_format,
            ProjectionSignal.team_count == team_count,
            ProjectionSignal.fetched_at == latest_signal_at,
        )
    ).all()
    latest_evaluated_season = session.scalar(
        select(func.max(SourceReliability.evaluated_season)).where(
            SourceReliability.scoring_format == scoring_format
        )
    )
    reliability_rows = (
        session.scalars(
            select(SourceReliability).where(
                SourceReliability.scoring_format == scoring_format,
                SourceReliability.evaluated_season == latest_evaluated_season,
            )
        ).all()
        if latest_evaluated_season is not None
        else []
    )
    weights = {row.source: row.normalized_weight for row in reliability_rows}
    signals = [
        {
            "source": signal.source,
            "name": player.name,
            "position": player.position,
            "projected_points": signal.projected_points,
            "source_rank": signal.source_rank,
            "source_adp": signal.source_adp,
        }
        for signal, player in signal_rows
    ]
    consensus = compute_consensus_projected_points(signals, weights)
    if not consensus:
        return None
    return {
        "consensus": consensus,
        "fetched_at": latest_signal_at,
        "source_reliability": [
            {
                "source": row.source,
                "weight": row.normalized_weight,
                "sample_size": row.sample_size,
                "rank_correlation": row.rank_correlation,
                "mean_absolute_rank_error": row.mean_absolute_rank_error,
                "evaluated_season": row.evaluated_season,
            }
            for row in reliability_rows
        ],
    }


def _fetch_json(url: str, headers: Mapping[str, str] | None = None) -> dict[str, Any]:
    request_headers = {"User-Agent": "Ordinal/0.1 personal fantasy draft tool"}
    request_headers.update(headers or {})
    with urlopen(Request(url, headers=request_headers), timeout=15) as response:
        payload: dict[str, Any] = json.load(response)
    return payload


def fetch_espn_players(season: int, scoring_format: str) -> dict[str, Any]:
    """Fetch ESPN's experimental, public, undocumented fantasy player payload."""

    rank_type = "STANDARD" if scoring_format == "standard" else "PPR"
    fantasy_filter = {
        "players": {
            "filterSlotIds": {"value": [0, 2, 4, 6, 16, 17, 20, 21, 23]},
            "limit": 1000,
            "sortDraftRanks": {
                "sortPriority": 100,
                "sortAsc": True,
                "value": rank_type,
            },
        }
    }
    url = (
        "https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/"
        f"seasons/{season}/segments/0/leaguedefaults/3"
        "?view=kona_player_info&view=player_stats"
    )
    return _fetch_json(url, {"X-Fantasy-Filter": json.dumps(fantasy_filter)})


def fetch_ffc_archive(season: int, scoring_format: str, team_count: int) -> dict[str, Any]:
    scoring_path = {
        "standard": "standard",
        "half_ppr": "half-ppr",
        "ppr": "ppr",
    }[scoring_format]
    return _fetch_json(
        "https://fantasyfootballcalculator.com/api/v1/adp/"
        f"{scoring_path}?position=all&teams={team_count}&year={season}"
    )


def fetch_mfl_adp(season: int, scoring_format: str, team_count: int) -> dict[str, Any]:
    parameters = {
        "TYPE": "adp",
        "L": "",
        "IS_PPR": 0 if scoring_format == "standard" else 1,
        "IS_KEEPER": 0,
        "IS_MOCK": 1,
        "TEAMS": team_count,
        "JSON": 1,
    }
    return _fetch_json(f"https://api.myfantasyleague.com/{season}/export?{urlencode(parameters)}")


def fetch_mfl_players(season: int) -> dict[str, Any]:
    parameters = {"TYPE": "players", "DETAILS": 1, "JSON": 1}
    return _fetch_json(f"https://api.myfantasyleague.com/{season}/export?{urlencode(parameters)}")


def _espn_rows(
    payload: Mapping[str, Any],
    scoring_format: str,
    season: int | None = None,
) -> list[dict[str, Any]]:
    rank_type = "STANDARD" if scoring_format == "standard" else "PPR"
    rows = []
    for item in payload.get("players", []):
        player = item.get("player", item)
        position = ESPN_POSITION_IDS.get(player.get("defaultPositionId"))
        if position is None or not player.get("fullName"):
            continue
        projected_points = None
        actual_points = None
        for stats in player.get("stats", []):
            if season is not None and stats.get("seasonId", season) != season:
                continue
            points = stats.get("appliedTotal")
            if not isinstance(points, (int, float)):
                continue
            if stats.get("statSourceId") == 1 and (stats.get("scoringPeriodId") in (None, 0)):
                projected_points = float(points)
            elif stats.get("statSourceId") == 0 and (stats.get("scoringPeriodId") in (None, 0)):
                actual_points = float(points)
        rank = player.get("draftRanksByRankType", {}).get(rank_type, {}).get("rank")
        rows.append(
            {
                "external_id": str(player["id"]),
                "name": player["fullName"],
                "position": position,
                "nfl_team": player.get("proTeamId"),
                "projected_points": projected_points,
                "actual_points": actual_points,
                "rank": float(rank) if isinstance(rank, (int, float)) else None,
            }
        )
    return rows


def _mfl_players(payload: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    container = payload.get("players", {})
    players = container.get("player", []) if isinstance(container, Mapping) else []
    if isinstance(players, Mapping):
        players = [players]
    result = {}
    for player in players:
        player_id = str(player.get("id", ""))
        name = player.get("name")
        if not player_id or not name:
            continue
        position = str(player.get("position", "")).upper()
        position = "DST" if position == "DEF" else position
        if position not in ESPN_POSITION_IDS.values():
            continue
        result[player_id] = {
            "external_id": player_id,
            "name": name,
            "position": position,
            "nfl_team": player.get("team"),
        }
    return result


def _mfl_adp_rows(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    container = payload.get("adp", {})
    rows = container.get("player", []) if isinstance(container, Mapping) else []
    if isinstance(rows, Mapping):
        rows = [rows]
    parsed = []
    for index, row in enumerate(rows, start=1):
        adp = row.get("averagePick", row.get("adp"))
        rank = row.get("rank", index)
        if not isinstance(adp, (int, float, str)):
            continue
        try:
            parsed.append(
                {
                    "external_id": str(row["id"]),
                    "adp": float(adp),
                    "rank": float(rank),
                }
            )
        except (KeyError, TypeError, ValueError):
            continue
    return parsed


def _ffc_order(payload: Mapping[str, Any]) -> list[str]:
    valid = [
        row
        for row in payload.get("players", [])
        if row.get("name") and isinstance(row.get("adp"), (int, float))
    ]
    return [row["name"] for row in sorted(valid, key=lambda row: row["adp"])]


def _espn_historical_order(rows: Sequence[Mapping[str, Any]]) -> list[str]:
    projected = sorted(
        (row for row in rows if row.get("projected_points") is not None),
        key=lambda row: row["projected_points"],
        reverse=True,
    )
    projection_rank = {row["name"]: index for index, row in enumerate(projected, start=1)}
    eligible = [
        row for row in rows if row.get("rank") is not None or row["name"] in projection_rank
    ]
    return [
        row["name"]
        for row in sorted(
            eligible,
            key=lambda row: (
                (float(row["rank"]) + projection_rank[row["name"]]) / 2
                if row.get("rank") is not None and row["name"] in projection_rank
                else float(row.get("rank") or projection_rank[row["name"]])
            ),
        )
    ]


def _upsert_player(
    session: Session,
    source: str,
    external_id: str,
    name: str,
    position: str,
    nfl_team: str | None,
) -> Player:
    player = session.scalar(
        select(Player).where(
            Player.source == source,
            Player.external_id == external_id,
        )
    )
    if player is None:
        player = Player(
            source=source,
            external_id=external_id,
            name=name,
            position=position,
            nfl_team=nfl_team,
            bye_week=None,
        )
        session.add(player)
        session.flush()
    else:
        player.name = name
        player.position = position
        player.nfl_team = nfl_team
    return player


def import_projection_signals(
    session: Session,
    scoring_format: str,
    team_count: int,
) -> ProjectionImportResult:
    """Import 2026 signals and learn weights from public 2025 source evidence."""

    fetched_at = datetime.now(UTC)
    espn_current_payload = fetch_espn_players(CURRENT_SEASON, scoring_format)
    mfl_current_adp_payload = fetch_mfl_adp(CURRENT_SEASON, scoring_format, team_count)
    mfl_current_players_payload = fetch_mfl_players(CURRENT_SEASON)
    espn_historical_payload = fetch_espn_players(EVALUATION_SEASON, scoring_format)
    ffc_historical_payload = fetch_ffc_archive(EVALUATION_SEASON, scoring_format, team_count)
    mfl_historical_adp_payload = fetch_mfl_adp(EVALUATION_SEASON, scoring_format, team_count)
    mfl_historical_players_payload = fetch_mfl_players(EVALUATION_SEASON)

    signal_count = 0
    for row in _espn_rows(espn_current_payload, scoring_format, CURRENT_SEASON):
        if row["projected_points"] is None and row["rank"] is None:
            continue
        player = _upsert_player(
            session,
            ESPN_SOURCE,
            row["external_id"],
            row["name"],
            row["position"],
            str(row["nfl_team"]) if row["nfl_team"] is not None else None,
        )
        session.add(
            ProjectionSignal(
                player_id=player.id,
                source=ESPN_SOURCE,
                season=CURRENT_SEASON,
                scoring_format=scoring_format,
                team_count=team_count,
                projected_points=row["projected_points"],
                source_rank=row["rank"],
                source_adp=None,
                fetched_at=fetched_at,
            )
        )
        signal_count += 1

    latest_ffc = session.scalar(
        select(func.max(AdpSnapshot.fetched_at))
        .join(Player, Player.id == AdpSnapshot.player_id)
        .where(
            Player.source == FFC_SOURCE,
            AdpSnapshot.scoring_format == scoring_format,
            AdpSnapshot.team_count == team_count,
        )
    )
    if latest_ffc is not None:
        ffc_rows = session.execute(
            select(Player, AdpSnapshot)
            .join(AdpSnapshot, AdpSnapshot.player_id == Player.id)
            .where(
                Player.source == FFC_SOURCE,
                AdpSnapshot.scoring_format == scoring_format,
                AdpSnapshot.team_count == team_count,
                AdpSnapshot.fetched_at == latest_ffc,
            )
        ).all()
        for player, snapshot in ffc_rows:
            session.add(
                ProjectionSignal(
                    player_id=player.id,
                    source=FFC_SOURCE,
                    season=CURRENT_SEASON,
                    scoring_format=scoring_format,
                    team_count=team_count,
                    projected_points=None,
                    source_rank=None,
                    source_adp=snapshot.adp,
                    fetched_at=fetched_at,
                )
            )
            signal_count += 1

    current_mfl_players = _mfl_players(mfl_current_players_payload)
    for adp_row in _mfl_adp_rows(mfl_current_adp_payload):
        identity = current_mfl_players.get(adp_row["external_id"])
        if identity is None:
            continue
        player = _upsert_player(session, MFL_SOURCE, **identity)
        session.add(
            ProjectionSignal(
                player_id=player.id,
                source=MFL_SOURCE,
                season=CURRENT_SEASON,
                scoring_format=scoring_format,
                team_count=team_count,
                projected_points=None,
                source_rank=adp_row["rank"],
                source_adp=adp_row["adp"],
                fetched_at=fetched_at,
            )
        )
        signal_count += 1

    historical_espn_rows = _espn_rows(
        espn_historical_payload,
        scoring_format,
        EVALUATION_SEASON,
    )
    actual_points = {
        normalize_player_name(row["name"]): float(row["actual_points"])
        for row in historical_espn_rows
        if row["actual_points"] is not None
    }
    positions = {
        normalize_player_name(row["name"]): str(row["position"])
        for row in historical_espn_rows
    }
    historical_mfl_players = _mfl_players(mfl_historical_players_payload)
    mfl_order = [
        historical_mfl_players[row["external_id"]]["name"]
        for row in sorted(_mfl_adp_rows(mfl_historical_adp_payload), key=lambda row: row["adp"])
        if row["external_id"] in historical_mfl_players
    ]
    evaluations = {
        ESPN_SOURCE: evaluate_source_ranking_by_position(
            _espn_historical_order(historical_espn_rows),
            actual_points,
            positions,
        ),
        FFC_SOURCE: evaluate_source_ranking_by_position(
            _ffc_order(ffc_historical_payload),
            actual_points,
            positions,
        ),
        MFL_SOURCE: evaluate_source_ranking_by_position(
            mfl_order,
            actual_points,
            positions,
        ),
    }
    weights = normalize_reliability_scores(evaluations)
    evaluated_at = fetched_at
    for source, (sample_size, correlation, mean_error) in evaluations.items():
        reliability = session.scalar(
            select(SourceReliability).where(
                SourceReliability.source == source,
                SourceReliability.evaluated_season == EVALUATION_SEASON,
                SourceReliability.scoring_format == scoring_format,
            )
        )
        if reliability is None:
            reliability = SourceReliability(
                source=source,
                evaluated_season=EVALUATION_SEASON,
                scoring_format=scoring_format,
                sample_size=sample_size,
                rank_correlation=correlation,
                mean_absolute_rank_error=mean_error,
                normalized_weight=weights[source],
                evaluated_at=evaluated_at,
            )
            session.add(reliability)
        else:
            reliability.sample_size = sample_size
            reliability.rank_correlation = correlation
            reliability.mean_absolute_rank_error = mean_error
            reliability.normalized_weight = weights[source]
            reliability.evaluated_at = evaluated_at

    return ProjectionImportResult(
        signal_count=signal_count,
        reliability_count=len(evaluations),
        fetched_at=fetched_at,
    )
