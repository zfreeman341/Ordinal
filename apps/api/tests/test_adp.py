from datetime import UTC, datetime

from fastapi.testclient import TestClient
from sqlalchemy import select

from ordinal_api.persistence.models import AdpSnapshot, Player
from ordinal_api.services.adp import import_ffc_adp
from ordinal_api.services.projections import ProjectionImportResult


def test_import_combines_ffc_players_with_espn_kickers(
    client: TestClient,
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        "ordinal_api.services.adp.fetch_ffc_adp",
        lambda _scoring_format, _team_count: {
            "players": [
                {
                    "player_id": 1,
                    "name": "Example Runner",
                    "position": "RB",
                    "team": "TST",
                    "bye": 8,
                    "adp": 10.0,
                }
            ]
        },
    )
    monkeypatch.setattr(
        "ordinal_api.services.adp.fetch_espn_kickers",
        lambda _scoring_format: [
            {
                "external_id": "3953687",
                "name": "Brandon Aubrey",
                "adp": 84.99,
            }
        ],
    )

    with client.app.state.database.session() as session:
        imported, fetched_at = import_ffc_adp(session, "ppr", 12)
        rows = session.execute(
            select(Player, AdpSnapshot)
            .join(AdpSnapshot)
            .where(AdpSnapshot.fetched_at == fetched_at)
            .order_by(Player.position)
        ).all()

    assert imported == 2
    assert [(player.name, player.position) for player, _ in rows] == [
        ("Brandon Aubrey", "K"),
        ("Example Runner", "RB"),
    ]


def test_refresh_imports_projection_and_reliability_layers(
    client: TestClient,
    monkeypatch,
) -> None:
    fetched_at = datetime.now(UTC)
    monkeypatch.setattr(
        "ordinal_api.api.rankings.import_ffc_adp",
        lambda _session, _scoring, _teams: (4, fetched_at),
    )
    monkeypatch.setattr(
        "ordinal_api.api.rankings.import_projection_signals",
        lambda _session, _scoring, _teams: ProjectionImportResult(
            signal_count=9,
            reliability_count=3,
            fetched_at=fetched_at,
        ),
    )

    response = client.post(
        "/api/rankings/refresh",
        json={"scoring_format": "ppr", "team_count": 12},
    )

    assert response.status_code == 200
    assert response.json()["projection_signals"] == 9
    assert response.json()["reliability_metrics"] == 3
