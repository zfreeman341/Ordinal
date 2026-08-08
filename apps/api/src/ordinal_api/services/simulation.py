import json
from typing import Any
from urllib.request import Request, urlopen

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ordinal_api.persistence.models import AdpSnapshot, DraftPick, DraftSession, Player
from ordinal_api.services.recommendations import team_for_pick
from ordinal_api.services.roster import (
    POSITION_CONFIG_KEYS,
    fills_required_slot,
    must_fill_required_slot,
)

ESPN_POSITION_IDS = {
    1: "QB",
    2: "RB",
    3: "WR",
    4: "TE",
    5: "K",
    16: "DST",
}


def fetch_espn_default_order(scoring_format: str) -> list[dict[str, str]]:
    rank_type = "STANDARD" if scoring_format == "standard" else "PPR"
    url = (
        "https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/"
        "seasons/2026/segments/0/leaguedefaults/3?view=kona_player_info"
    )
    fantasy_filter = {
        "players": {
            "filterSlotIds": {"value": [0, 2, 4, 6, 16, 17, 20, 21, 23]},
            "limit": 500,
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

    ranked_players = []
    for item in payload.get("players", []):
        player = item["player"]
        position = ESPN_POSITION_IDS.get(player.get("defaultPositionId"))
        if position is None:
            continue
        ranked_players.append(
            {
                "name": player["fullName"],
                "position": position,
            }
        )
    return ranked_players


def get_yahoo_proxy_order(
    session: Session,
    draft: DraftSession,
) -> list[dict[str, str]]:
    latest_snapshot = session.scalar(
        select(func.max(AdpSnapshot.fetched_at)).where(
            AdpSnapshot.scoring_format == draft.scoring_format,
            AdpSnapshot.team_count == draft.team_count,
        )
    )
    if latest_snapshot is None:
        return []

    rows = session.execute(
        select(Player)
        .join(AdpSnapshot, AdpSnapshot.player_id == Player.id)
        .where(
            AdpSnapshot.scoring_format == draft.scoring_format,
            AdpSnapshot.team_count == draft.team_count,
            AdpSnapshot.fetched_at == latest_snapshot,
        )
        .order_by(AdpSnapshot.adp)
    ).scalars()
    return [{"name": player.name, "position": player.position} for player in rows]


def simulation_candidate_allowed(
    position: str,
    counts: dict[str, int],
    roster_config: dict[str, int],
    current_round: int,
    team_picks_made: int | None = None,
) -> bool:
    config_key = POSITION_CONFIG_KEYS.get(position)
    if config_key is None:
        return False

    configured_slots = roster_config.get(config_key, 0)
    position_count = counts.get(position, 0)
    total_rounds = max(sum(roster_config.values()), 1)

    if configured_slots <= 0:
        return False

    picks_made = sum(counts.values()) if team_picks_made is None else team_picks_made
    force_required_position = must_fill_required_slot(counts, roster_config, picks_made)
    if force_required_position and not fills_required_slot(position, counts, roster_config):
        return False

    if position in {"DST", "K"}:
        return position_count < configured_slots and (
            force_required_position or current_round >= max(total_rounds - 1, 1)
        )

    if position in {"QB", "TE"} and position_count >= configured_slots:
        core_starter_open = any(
            counts.get(core_position, 0) < roster_config.get(POSITION_CONFIG_KEYS[core_position], 0)
            for core_position in ("QB", "RB", "WR", "TE")
        )
        return not core_starter_open and position_count < configured_slots + 1

    return True


def simulate_to_user_pick(
    session: Session,
    draft: DraftSession,
    source: str,
) -> int:
    current_pick = len(draft.picks) + 1
    if team_for_pick(current_pick, draft.team_count) == draft.draft_position:
        return 0

    order = (
        fetch_espn_default_order(draft.scoring_format)
        if source == "espn"
        else get_yahoo_proxy_order(session, draft)
    )
    if not order:
        raise ValueError("No ranking data is available for this simulation source")

    drafted_names = {pick.player_name.casefold() for pick in draft.picks}
    team_rosters: dict[int, dict[str, int]] = {
        team_slot: {} for team_slot in range(1, draft.team_count + 1)
    }
    team_pick_counts = {team_slot: 0 for team_slot in range(1, draft.team_count + 1)}
    for pick in draft.picks:
        team_slot = team_for_pick(pick.pick_number, draft.team_count)
        team_pick_counts[team_slot] += 1
        if pick.position is None:
            continue
        team_counts = team_rosters[team_slot]
        team_counts[pick.position] = team_counts.get(pick.position, 0) + 1

    simulated = 0
    total_picks = sum(draft.roster_config.values()) * draft.team_count

    while team_for_pick(current_pick, draft.team_count) != draft.draft_position:
        if current_pick > total_picks:
            raise ValueError("The draft is complete")

        team_slot = team_for_pick(current_pick, draft.team_count)
        current_round = ((current_pick - 1) // draft.team_count) + 1
        team_counts = team_rosters[team_slot]
        selection = next(
            (
                player
                for player in order
                if player["name"].casefold() not in drafted_names
                and simulation_candidate_allowed(
                    player["position"],
                    team_counts,
                    draft.roster_config,
                    current_round,
                    team_pick_counts[team_slot],
                )
            ),
            None,
        )
        if selection is None:
            raise ValueError("The simulation ranking ran out of available players")

        session.add(
            DraftPick(
                draft_session_id=draft.id,
                pick_number=current_pick,
                player_name=selection["name"],
                position=selection["position"],
                source=f"simulation_{source}",
            )
        )
        drafted_names.add(selection["name"].casefold())
        selected_position = selection["position"]
        team_counts[selected_position] = team_counts.get(selected_position, 0) + 1
        team_pick_counts[team_slot] += 1
        current_pick += 1
        simulated += 1

    session.commit()
    return simulated
