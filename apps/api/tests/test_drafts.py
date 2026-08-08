from fastapi.testclient import TestClient

from ordinal_api.services.simulation import simulation_candidate_allowed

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


def test_create_draft_record_pick_and_undo(client: TestClient) -> None:
    create_response = client.post(
        "/api/drafts",
        json={
            "name": "Home League",
            "platform": "yahoo",
            "team_count": 12,
            "draft_position": 7,
            "scoring_format": "half_ppr",
        },
    )

    assert create_response.status_code == 201
    draft = create_response.json()
    assert draft["name"] == "Home League"
    assert draft["draft_position"] == 7
    assert draft["scoring_preset"] == "espn"
    assert draft["roster_config"] == {
        "qb": 1,
        "rb": 2,
        "wr": 2,
        "te": 1,
        "flex": 1,
        "dst": 1,
        "k": 1,
        "bench": 6,
    }
    assert draft["picks"] == []

    position_response = client.patch(
        f"/api/drafts/{draft['id']}/position",
        json={"draft_position": 9},
    )
    assert position_response.status_code == 200
    assert position_response.json()["draft_position"] == 9

    pick_response = client.post(
        f"/api/drafts/{draft['id']}/picks",
        json={"player_name": "Example Player", "position": "RB"},
    )

    assert pick_response.status_code == 201
    assert pick_response.json()["picks"][0] | {
        "created_at": "ignored",
        "id": 0,
    } == {
        "id": 0,
        "pick_number": 1,
        "player_name": "Example Player",
        "position": "RB",
        "source": "manual",
        "created_at": "ignored",
    }

    undo_response = client.delete(f"/api/drafts/{draft['id']}/picks/latest")
    assert undo_response.status_code == 204

    get_response = client.get(f"/api/drafts/{draft['id']}")
    assert get_response.status_code == 200
    assert get_response.json()["picks"] == []

    delete_response = client.delete(f"/api/drafts/{draft['id']}")
    assert delete_response.status_code == 204
    assert client.get("/api/drafts").json() == []


def test_rejects_invalid_team_count(client: TestClient) -> None:
    response = client.post(
        "/api/drafts",
        json={
            "name": "Too Small",
            "platform": "manual",
            "team_count": 2,
            "draft_position": 1,
            "scoring_format": "ppr",
        },
    )

    assert response.status_code == 422


def test_simulates_espn_order_until_user_pick(
    client: TestClient,
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        "ordinal_api.services.simulation.fetch_espn_default_order",
        lambda _scoring_format: [
            {"name": "First Player", "position": "RB"},
            {"name": "Second Player", "position": "WR"},
            {"name": "Third Player", "position": "QB"},
        ],
    )
    draft = client.post(
        "/api/drafts",
        json={
            "name": "Simulation League",
            "platform": "espn",
            "team_count": 4,
            "draft_position": 3,
            "scoring_format": "ppr",
        },
    ).json()

    response = client.post(
        f"/api/drafts/{draft['id']}/simulate-to-my-pick",
        json={"source": "espn"},
    )

    assert response.status_code == 200
    result = response.json()
    assert result["simulated_picks"] == 2
    assert result["source_description"] == "Live ESPN default order"
    assert [
        (pick["pick_number"], pick["player_name"], pick["source"])
        for pick in result["draft"]["picks"]
    ] == [
        (1, "First Player", "simulation_espn"),
        (2, "Second Player", "simulation_espn"),
    ]


def test_simulation_enforces_sensible_roster_limits() -> None:
    incomplete_roster = {"TE": 1, "RB": 1}
    complete_core = {"QB": 1, "RB": 2, "WR": 2, "TE": 1}

    assert (
        simulation_candidate_allowed("TE", incomplete_roster, DEFAULT_ROSTER, current_round=5)
        is False
    )
    assert (
        simulation_candidate_allowed("TE", complete_core, DEFAULT_ROSTER, current_round=9) is True
    )
    assert (
        simulation_candidate_allowed(
            "TE",
            {**complete_core, "TE": 2},
            DEFAULT_ROSTER,
            current_round=9,
        )
        is False
    )
    assert (
        simulation_candidate_allowed("DST", complete_core, DEFAULT_ROSTER, current_round=8) is False
    )
    assert (
        simulation_candidate_allowed("DST", complete_core, DEFAULT_ROSTER, current_round=14) is True
    )

    final_round_roster = {
        "QB": 1,
        "RB": 5,
        "WR": 5,
        "TE": 1,
        "DST": 1,
        "K": 0,
    }
    assert (
        simulation_candidate_allowed(
            "K",
            final_round_roster,
            DEFAULT_ROSTER,
            current_round=15,
            team_picks_made=14,
        )
        is True
    )
    assert (
        simulation_candidate_allowed(
            "RB",
            final_round_roster,
            DEFAULT_ROSTER,
            current_round=15,
            team_picks_made=14,
        )
        is False
    )


def test_rejects_picks_after_configured_roster_is_full(client: TestClient) -> None:
    draft = client.post(
        "/api/drafts",
        json={
            "name": "One Round",
            "platform": "manual",
            "team_count": 4,
            "draft_position": 1,
            "scoring_format": "ppr",
            "roster_config": {
                "qb": 1,
                "rb": 0,
                "wr": 0,
                "te": 0,
                "flex": 0,
                "dst": 0,
                "k": 0,
                "bench": 0,
            },
        },
    ).json()

    for pick_number in range(1, 5):
        response = client.post(
            f"/api/drafts/{draft['id']}/picks",
            json={"player_name": f"Quarterback {pick_number}", "position": "QB"},
        )
        assert response.status_code == 201

    response = client.post(
        f"/api/drafts/{draft['id']}/picks",
        json={"player_name": "Extra Quarterback", "position": "QB"},
    )
    assert response.status_code == 409
    assert response.json()["detail"] == "The draft is complete"
