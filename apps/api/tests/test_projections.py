from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from ordinal_api.persistence.models import (
    AdpSnapshot,
    Player,
    ProjectionSignal,
    SourceReliability,
)
from ordinal_api.services.projections import (
    _espn_rows,
    compute_consensus_projected_points,
    evaluate_source_ranking_by_position,
    import_projection_signals,
    normalize_player_name,
    spearman_rank_correlation,
)


def espn_payload(
    players: list[tuple[int, str, float, float, int]],
) -> dict:
    return {
        "players": [
            {
                "player": {
                    "id": player_id,
                    "fullName": name,
                    "defaultPositionId": 2,
                    "proTeamId": 1,
                    "draftRanksByRankType": {"PPR": {"rank": rank}},
                    "stats": [
                        {
                            "statSourceId": 1,
                            "scoringPeriodId": 0,
                            "appliedTotal": projected,
                        },
                        {
                            "statSourceId": 0,
                            "scoringPeriodId": 0,
                            "appliedTotal": actual,
                        },
                    ],
                }
            }
            for player_id, name, projected, actual, rank in players
        ]
    }


@pytest.fixture
def public_payloads(monkeypatch) -> None:
    current = espn_payload(
        [
            (1, "Alpha Runner", 300.0, 0.0, 1),
            (2, "Beta Runner", 200.0, 0.0, 2),
            (3, "Gamma Runner", 100.0, 0.0, 3),
        ]
    )
    historical = espn_payload(
        [
            (1, "Alpha Runner", 250.0, 300.0, 2),
            (2, "Beta Runner", 260.0, 200.0, 1),
            (3, "Gamma Runner", 100.0, 100.0, 3),
        ]
    )
    monkeypatch.setattr(
        "ordinal_api.services.projections.fetch_espn_players",
        lambda season, _scoring: current if season == 2026 else historical,
    )
    monkeypatch.setattr(
        "ordinal_api.services.projections.fetch_ffc_archive",
        lambda _season, _scoring, _teams: {
            "players": [
                {"name": "Alpha Runner", "adp": 1.0},
                {"name": "Beta Runner", "adp": 2.0},
                {"name": "Gamma Runner", "adp": 3.0},
            ]
        },
    )
    monkeypatch.setattr(
        "ordinal_api.services.projections.fetch_mfl_adp",
        lambda season, _scoring, _teams: {
            "adp": {
                "player": [
                    {"id": "30", "averagePick": 1.0, "rank": 1},
                    {"id": "20", "averagePick": 2.0, "rank": 2},
                    {"id": "10", "averagePick": 3.0, "rank": 3},
                ]
                if season == 2025
                else [
                    {"id": "10", "averagePick": 1.0, "rank": 1},
                    {"id": "20", "averagePick": 2.0, "rank": 2},
                    {"id": "30", "averagePick": 3.0, "rank": 3},
                ]
            }
        },
    )
    monkeypatch.setattr(
        "ordinal_api.services.projections.fetch_mfl_players",
        lambda _season: {
            "players": {
                "player": [
                    {"id": "10", "name": "Alpha Runner", "position": "RB", "team": "A"},
                    {"id": "20", "name": "Beta Runner", "position": "RB", "team": "B"},
                    {"id": "30", "name": "Gamma Runner", "position": "RB", "team": "C"},
                ]
            }
        },
    )


def test_projection_import_persists_signals_and_learned_reliability(
    client: TestClient,
    public_payloads,
) -> None:
    with client.app.state.database.session() as session:
        fetched_at = datetime.now(UTC)
        for external_id, name, adp in [
            ("10", "Alpha Runner", 2.0),
            ("20", "Beta Runner", 1.0),
            ("30", "Gamma Runner", 3.0),
        ]:
            player = Player(
                source="ffc",
                external_id=external_id,
                name=name,
                position="RB",
                nfl_team=None,
                bye_week=None,
            )
            session.add(player)
            session.flush()
            session.add(
                AdpSnapshot(
                    player_id=player.id,
                    scoring_format="ppr",
                    team_count=12,
                    adp=adp,
                    high_pick=None,
                    low_pick=None,
                    standard_deviation=None,
                    sample_size=None,
                    fetched_at=fetched_at,
                )
            )

        result = import_projection_signals(session, "ppr", 12)
        session.commit()
        signals = session.scalars(select(ProjectionSignal)).all()
        reliability = session.scalars(
            select(SourceReliability).order_by(SourceReliability.source)
        ).all()

    assert result.signal_count == 9
    assert {signal.source for signal in signals} == {"espn", "ffc", "mfl"}
    assert len(reliability) == 3
    assert sum(metric.normalized_weight for metric in reliability) == pytest.approx(1.0)
    assert next(metric for metric in reliability if metric.source == "mfl").normalized_weight == 0


def test_consensus_maps_adp_order_to_espn_position_curve() -> None:
    signals = [
        {
            "source": "espn",
            "name": "Alpha Runner Jr.",
            "position": "RB",
            "projected_points": 300.0,
            "source_rank": 1,
            "source_adp": None,
        },
        {
            "source": "espn",
            "name": "Beta Runner",
            "position": "RB",
            "projected_points": 200.0,
            "source_rank": 2,
            "source_adp": None,
        },
        {
            "source": "ffc",
            "name": "Beta Runner",
            "position": "RB",
            "projected_points": None,
            "source_rank": None,
            "source_adp": 1.0,
        },
        {
            "source": "ffc",
            "name": "Alpha Runner",
            "position": "RB",
            "projected_points": None,
            "source_rank": None,
            "source_adp": 2.0,
        },
    ]

    board = compute_consensus_projected_points(signals, {"espn": 0.75, "ffc": 0.25})
    alpha = next(row for row in board if row["normalized_name"] == "alpha runner")
    beta = next(row for row in board if row["normalized_name"] == "beta runner")

    assert normalize_player_name("Alpha Runner Jr.") == "alpha runner"
    assert normalize_player_name("Runner, Alpha") == "alpha runner"
    assert alpha["projected_points"] == pytest.approx(275.0)
    assert beta["projected_points"] == pytest.approx(225.0)
    assert alpha["source_count"] == 2
    assert alpha["disagreement"] > 0
    assert 0 <= alpha["confidence"] <= 1


def test_spearman_rank_correlation_has_expected_extremes() -> None:
    assert spearman_rank_correlation([1, 2, 3], [1, 2, 3]) == pytest.approx(1.0)
    assert spearman_rank_correlation([1, 2, 3], [3, 2, 1]) == pytest.approx(-1.0)


def test_espn_parser_uses_only_requested_season_stats() -> None:
    payload = espn_payload([(1, "Season Runner", 250.0, 200.0, 1)])
    stats = payload["players"][0]["player"]["stats"]
    stats[0]["seasonId"] = 2025
    stats[1]["seasonId"] = 2025
    stats.extend(
        [
            {
                "seasonId": 2026,
                "statSourceId": 1,
                "scoringPeriodId": 0,
                "appliedTotal": 310.0,
            },
            {
                "seasonId": 2026,
                "statSourceId": 0,
                "scoringPeriodId": 0,
                "appliedTotal": 0.0,
            },
        ]
    )

    row = _espn_rows(payload, "ppr", 2026)[0]

    assert row["projected_points"] == 310.0
    assert row["actual_points"] == 0.0


def test_reliability_is_evaluated_within_positions() -> None:
    source_order = ["QB Two", "RB One", "QB One", "RB Two"]
    actual_points = {"qb one": 400.0, "qb two": 350.0, "rb one": 300.0, "rb two": 200.0}
    positions = {"qb one": "QB", "qb two": "QB", "rb one": "RB", "rb two": "RB"}

    sample_size, correlation, mean_error = evaluate_source_ranking_by_position(
        source_order,
        actual_points,
        positions,
    )

    assert sample_size == 4
    assert correlation == pytest.approx(0.0)
    assert mean_error == pytest.approx(0.5)
