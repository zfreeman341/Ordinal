import json
from datetime import UTC, datetime
from typing import Any
from urllib.request import Request, urlopen

from sqlalchemy import select
from sqlalchemy.orm import Session

from ordinal_api.persistence.models import AdpSnapshot, Player

SCORING_PATHS = {
    "standard": "standard",
    "half_ppr": "half-ppr",
    "ppr": "ppr",
}
POSITIONS = {"QB", "RB", "WR", "TE", "K", "DST"}
ESPN_KICKER_SLOT_ID = 17


def fetch_ffc_adp(scoring_format: str, team_count: int) -> dict[str, Any]:
    scoring_path = SCORING_PATHS[scoring_format]
    url = (
        "https://fantasyfootballcalculator.com/api/v1/adp/"
        f"{scoring_path}?position=all&teams={team_count}&year=2026"
    )
    request = Request(
        url,
        headers={"User-Agent": "Ordinal/0.1 personal fantasy draft tool"},
    )
    with urlopen(request, timeout=15) as response:
        return json.load(response)


def fetch_espn_kickers(scoring_format: str) -> list[dict[str, Any]]:
    rank_type = "STANDARD" if scoring_format == "standard" else "PPR"
    url = (
        "https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/"
        "seasons/2026/segments/0/leaguedefaults/3?view=kona_player_info"
    )
    fantasy_filter = {
        "players": {
            "filterSlotIds": {"value": [ESPN_KICKER_SLOT_ID]},
            "limit": 100,
            "sortDraftRanks": {
                "sortPriority": 100,
                "sortAsc": True,
                "value": rank_type,
            },
        }
    }
    request = Request(
        url,
        headers={
            "X-Fantasy-Filter": json.dumps(fantasy_filter),
            "User-Agent": "Ordinal/0.1 personal fantasy draft tool",
        },
    )
    with urlopen(request, timeout=15) as response:
        payload: dict[str, Any] = json.load(response)

    kickers = []
    for item in payload.get("players", []):
        player = item["player"]
        if player.get("defaultPositionId") != 5:
            continue
        rank = player.get("draftRanksByRankType", {}).get(rank_type, {}).get("rank")
        adp = player.get("ownership", {}).get("averageDraftPosition")
        if not isinstance(adp, (int, float)) or adp <= 0:
            adp = rank
        if not isinstance(adp, (int, float)):
            continue
        kickers.append(
            {
                "external_id": str(player["id"]),
                "name": player["fullName"],
                "adp": float(adp),
            }
        )
    return kickers


def import_ffc_adp(
    session: Session,
    scoring_format: str,
    team_count: int,
) -> tuple[int, datetime]:
    payload = fetch_ffc_adp(scoring_format, team_count)
    espn_kickers = fetch_espn_kickers(scoring_format)
    fetched_at = datetime.now(UTC)
    imported = 0

    for row in payload.get("players", []):
        position = "DST" if row.get("position") == "DEF" else row.get("position")
        if position not in POSITIONS:
            continue

        external_id = str(row["player_id"])
        player = session.scalar(
            select(Player).where(
                Player.source == "ffc",
                Player.external_id == external_id,
            )
        )
        if player is None:
            player = Player(
                source="ffc",
                external_id=external_id,
                name=row["name"],
                position=position,
                nfl_team=row.get("team"),
                bye_week=row.get("bye"),
            )
            session.add(player)
            session.flush()
        else:
            player.name = row["name"]
            player.position = position
            player.nfl_team = row.get("team")
            player.bye_week = row.get("bye")

        session.add(
            AdpSnapshot(
                player_id=player.id,
                scoring_format=scoring_format,
                team_count=team_count,
                adp=float(row["adp"]),
                high_pick=row.get("high"),
                low_pick=row.get("low"),
                standard_deviation=row.get("stdev"),
                sample_size=row.get("times_drafted"),
                fetched_at=fetched_at,
            )
        )
        imported += 1

    for row in espn_kickers:
        player = session.scalar(
            select(Player).where(
                Player.source == "espn",
                Player.external_id == row["external_id"],
            )
        )
        if player is None:
            player = Player(
                source="espn",
                external_id=row["external_id"],
                name=row["name"],
                position="K",
                nfl_team=None,
                bye_week=None,
            )
            session.add(player)
            session.flush()
        else:
            player.name = row["name"]
            player.position = "K"

        session.add(
            AdpSnapshot(
                player_id=player.id,
                scoring_format=scoring_format,
                team_count=team_count,
                adp=row["adp"],
                high_pick=None,
                low_pick=None,
                standard_deviation=None,
                sample_size=None,
                fetched_at=fetched_at,
            )
        )
        imported += 1

    return imported, fetched_at
