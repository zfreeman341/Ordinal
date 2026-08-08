from datetime import UTC, datetime

from fastapi.testclient import TestClient

from ordinal_api.persistence.models import AdpSnapshot, Player
from ordinal_api.services.recommendations import (
    _marginal_roster_value,
    _pick_eligible,
    add_vorp,
    compute_replacement_baselines,
    expected_two_pick_value,
    next_pick_for_team,
    positional_starter_demand,
    roster_fit,
    team_for_pick,
)

DEFAULT_ROSTER = {
    "qb": 1,
    "rb": 2,
    "wr": 2,
    "te": 1,
    "flex": 1,
    "dst": 1,
    "k": 1,
    "bench": 6,
}


def test_snake_draft_team_assignment() -> None:
    assert [team_for_pick(pick, 4) for pick in range(1, 9)] == [1, 2, 3, 4, 4, 3, 2, 1]
    assert next_pick_for_team(current_pick=3, team_count=4, team_slot=2) == 7
    assert next_pick_for_team(current_pick=4, team_count=4, team_slot=4) == 4


def test_roster_fit_prioritizes_starters_and_suppresses_special_teams() -> None:
    counts = {"WR": 3, "DST": 1}

    qb_fit, qb_reason, qb_excluded = roster_fit("QB", counts, DEFAULT_ROSTER, current_round=8)
    wr_fit, _, wr_excluded = roster_fit("WR", counts, DEFAULT_ROSTER, current_round=8)
    _, dst_reason, dst_excluded = roster_fit("DST", counts, DEFAULT_ROSTER, current_round=8)
    early_k_fit, early_k_reason, early_k_excluded = roster_fit(
        "K",
        counts,
        DEFAULT_ROSTER,
        current_round=8,
    )

    assert qb_fit > wr_fit
    assert qb_reason == "fills open QB starter slot"
    assert qb_excluded is False
    assert wr_excluded is False
    assert dst_excluded is True
    assert dst_reason == "DST slot already filled"
    assert early_k_fit == 5.0
    assert early_k_reason == "wait until round 14 for K"
    assert early_k_excluded is False


def test_replacement_demand_allocates_flex_and_vorp_beats_raw_points() -> None:
    demand = positional_starter_demand(10, DEFAULT_ROSTER)
    assert demand["RB"] == 24
    assert demand["WR"] == 25
    assert demand["TE"] == 11

    compact_roster = {
        "qb": 1,
        "rb": 1,
        "wr": 0,
        "te": 0,
        "flex": 0,
        "dst": 0,
        "k": 0,
        "bench": 0,
    }
    consensus = [
        {"name": "Elite QB", "position": "QB", "projected_points": 400.0},
        {"name": "QB Two", "position": "QB", "projected_points": 390.0},
        {"name": "Replacement QB", "position": "QB", "projected_points": 380.0},
        {"name": "Elite RB", "position": "RB", "projected_points": 300.0},
        {"name": "RB Two", "position": "RB", "projected_points": 250.0},
        {"name": "Replacement RB", "position": "RB", "projected_points": 200.0},
    ]

    baselines = compute_replacement_baselines(consensus, 2, compact_roster)
    valued = add_vorp(consensus, baselines)
    elite_qb = next(player for player in valued if player["name"] == "Elite QB")
    elite_rb = next(player for player in valued if player["name"] == "Elite RB")

    assert baselines == {"QB": 380.0, "RB": 200.0}
    assert elite_rb["projected_points"] < elite_qb["projected_points"]
    assert elite_rb["vorp"] > elite_qb["vorp"]


def test_two_pick_value_prefers_open_qb_over_fourth_receiver() -> None:
    counts = {"WR": 3}
    qb = {"position": "QB", "vorp": 40.0, "confidence": 1.0}
    fourth_wr = {"position": "WR", "vorp": 50.0, "confidence": 1.0}

    qb_now = _marginal_roster_value(qb, counts, DEFAULT_ROSTER)
    wr_now = _marginal_roster_value(fourth_wr, counts, DEFAULT_ROSTER)
    qb_first = expected_two_pick_value(qb_now, 1.0, [(wr_now, 0.8)])
    wr_first = expected_two_pick_value(wr_now, 1.0, [(qb_now, 0.5)])

    assert qb_now == 40.0
    assert wr_now == 0.0
    assert qb_first > wr_first


def test_projection_pick_eligibility_delays_and_requires_k_dst() -> None:
    assert _pick_eligible("K", {}, DEFAULT_ROSTER, current_round=8) is False
    assert _pick_eligible("DST", {}, DEFAULT_ROSTER, current_round=14) is True
    assert _pick_eligible("DST", {"DST": 1}, DEFAULT_ROSTER, current_round=14) is False


def test_recommendations_require_refreshed_rankings(client: TestClient) -> None:
    draft = client.post(
        "/api/drafts",
        json={
            "name": "Recommendation Test",
            "platform": "manual",
            "team_count": 10,
            "draft_position": 3,
            "scoring_format": "standard",
        },
    ).json()

    response = client.get(f"/api/drafts/{draft['id']}/recommendations")

    assert response.status_code == 409


def test_recommendations_account_for_pick_location(client: TestClient) -> None:
    draft = client.post(
        "/api/drafts",
        json={
            "name": "Location Value",
            "platform": "manual",
            "team_count": 12,
            "draft_position": 12,
            "scoring_format": "half_ppr",
        },
    ).json()
    fetched_at = datetime.now(UTC)

    with client.app.state.database.session() as session:
        early_player = Player(
            source="test",
            external_id="early",
            name="Early Favorite",
            position="RB",
            nfl_team="AAA",
        )
        slot_player = Player(
            source="test",
            external_id="slot",
            name="Slot Target",
            position="WR",
            nfl_team="BBB",
        )
        session.add_all([early_player, slot_player])
        session.flush()
        session.add_all(
            [
                AdpSnapshot(
                    player_id=early_player.id,
                    scoring_format="half_ppr",
                    team_count=12,
                    adp=1.0,
                    standard_deviation=1.0,
                    fetched_at=fetched_at,
                ),
                AdpSnapshot(
                    player_id=slot_player.id,
                    scoring_format="half_ppr",
                    team_count=12,
                    adp=12.0,
                    standard_deviation=2.0,
                    fetched_at=fetched_at,
                ),
            ]
        )
        session.commit()

    future_board = client.get(f"/api/drafts/{draft['id']}/recommendations").json()
    assert future_board["projection_mode"] is False
    assert future_board["source"].startswith("ADP fallback:")
    assert future_board["recommendations"][0]["vorp"] is None
    assert future_board["next_user_pick"] == 12
    assert future_board["recommendations"][0]["name"] == "Early Favorite"
    assert future_board["pick_targets"][0]["name"] == "Slot Target"

    for pick in range(1, 12):
        client.post(
            f"/api/drafts/{draft['id']}/picks",
            json={"player_name": f"Other Player {pick}", "position": "TE"},
        )

    on_clock_board = client.get(f"/api/drafts/{draft['id']}/recommendations").json()
    assert on_clock_board["is_user_turn"] is True
    assert on_clock_board["availability_target_pick"] == 13
    assert on_clock_board["pick_targets"][0]["name"] == "Early Favorite"
    assert on_clock_board["pick_targets"][0]["draft_value"] == 11.0


def test_elite_running_back_stays_above_quarterback_at_pick_one(
    client: TestClient,
) -> None:
    draft = client.post(
        "/api/drafts",
        json={
            "name": "First Overall Regression",
            "platform": "manual",
            "team_count": 12,
            "draft_position": 1,
            "scoring_format": "ppr",
        },
    ).json()
    fetched_at = datetime.now(UTC)

    with client.app.state.database.session() as session:
        players = [
            Player(
                source="regression",
                external_id=external_id,
                name=name,
                position=position,
                nfl_team="TST",
            )
            for external_id, name, position in [
                ("gibbs", "Jahmyr Gibbs", "RB"),
                ("bijan", "Bijan Robinson", "RB"),
                ("allen", "Josh Allen", "QB"),
                ("lamar", "Lamar Jackson", "QB"),
            ]
        ]
        session.add_all(players)
        session.flush()
        session.add_all(
            [
                AdpSnapshot(
                    player_id=player.id,
                    scoring_format="ppr",
                    team_count=12,
                    adp=adp,
                    standard_deviation=deviation,
                    fetched_at=fetched_at,
                )
                for player, adp, deviation in zip(
                    players,
                    [1.6, 2.0, 26.7, 50.0],
                    [1.0, 1.0, 4.0, 5.0],
                    strict=True,
                )
            ]
        )
        session.commit()

    board = client.get(f"/api/drafts/{draft['id']}/recommendations").json()

    assert board["current_pick"] == 1
    assert board["recommendations"][0]["name"] == "Jahmyr Gibbs"
    assert (
        next(player for player in board["recommendations"] if player["name"] == "Josh Allen")[
            "score"
        ]
        < board["recommendations"][0]["score"]
    )
