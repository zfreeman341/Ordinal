from math import erf, sqrt
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ordinal_api.persistence.models import AdpSnapshot, DraftSession, Player
from ordinal_api.services.projections import (
    load_latest_projection_consensus,
    normalize_player_name,
)
from ordinal_api.services.roster import (
    FLEX_POSITIONS,
    POSITION_CONFIG_KEYS,
    fills_required_slot,
    flex_slots_filled,
    must_fill_required_slot,
)

FLEX_DEMAND_ALLOCATION = {"RB": 0.4, "WR": 0.5, "TE": 0.1}
"""League-wide flex demand estimate; shares sum to one and preserve positional scarcity."""


def positional_starter_demand(
    team_count: int,
    roster_config: dict[str, int],
) -> dict[str, int]:
    """Return league-wide starter demand, allocating flex slots by documented shares."""

    demand = {
        position: team_count * roster_config.get(config_key, 0)
        for position, config_key in POSITION_CONFIG_KEYS.items()
    }
    flex_total = team_count * roster_config.get("flex", 0)
    exact_allocations = {
        position: flex_total * share for position, share in FLEX_DEMAND_ALLOCATION.items()
    }
    flex_allocations = {
        position: int(allocation) for position, allocation in exact_allocations.items()
    }
    remaining = flex_total - sum(flex_allocations.values())
    remainder_order = sorted(
        exact_allocations,
        key=lambda position: (
            exact_allocations[position] - flex_allocations[position],
            FLEX_DEMAND_ALLOCATION[position],
        ),
        reverse=True,
    )
    for position in remainder_order[:remaining]:
        flex_allocations[position] += 1
    for position, allocation in flex_allocations.items():
        demand[position] = demand.get(position, 0) + allocation
    return demand


def compute_replacement_baselines(
    consensus: list[dict[str, Any]],
    team_count: int,
    roster_config: dict[str, int],
) -> dict[str, float]:
    """Use the first player beyond projected starter demand as replacement level."""

    demand = positional_starter_demand(team_count, roster_config)
    baselines = {}
    for position, starter_count in demand.items():
        points = sorted(
            (
                float(player["projected_points"])
                for player in consensus
                if player["position"] == position
            ),
            reverse=True,
        )
        if points:
            baselines[position] = points[min(starter_count, len(points) - 1)]
    return baselines


def add_vorp(
    consensus: list[dict[str, Any]],
    replacement_baselines: dict[str, float],
) -> list[dict[str, Any]]:
    """Attach replacement points and value over replacement to consensus rows."""

    valued = []
    for player in consensus:
        replacement = replacement_baselines.get(player["position"])
        if replacement is None:
            continue
        valued.append(
            {
                **player,
                "replacement_points": replacement,
                "vorp": float(player["projected_points"]) - replacement,
            }
        )
    return valued


def expected_two_pick_value(
    candidate_value: float,
    candidate_available_probability: float,
    complements: list[tuple[float, float]],
) -> float:
    """Expected additive roster value for a target and its best following-turn option."""

    complement_value = max(
        (value * available_probability for value, available_probability in complements),
        default=0.0,
    )
    return candidate_value * candidate_available_probability + complement_value


def team_for_pick(pick_number: int, team_count: int) -> int:
    round_number = ((pick_number - 1) // team_count) + 1
    offset = (pick_number - 1) % team_count
    return offset + 1 if round_number % 2 else team_count - offset


def next_pick_for_team(current_pick: int, team_count: int, team_slot: int) -> int:
    for pick_number in range(current_pick, current_pick + (team_count * 2) + 1):
        if team_for_pick(pick_number, team_count) == team_slot:
            return pick_number
    raise RuntimeError("Unable to determine the next pick")


def normal_cdf(value: float, mean: float, standard_deviation: float) -> float:
    return 0.5 * (1 + erf((value - mean) / (standard_deviation * sqrt(2))))


def probability_gone(
    adp: float,
    standard_deviation: float | None,
    current_pick: int,
    target_pick: int,
) -> float:
    if target_pick <= current_pick:
        return 0.0

    deviation = max(standard_deviation or 6.0, 1.5)
    gone_now = normal_cdf(current_pick - 0.5, adp, deviation)
    gone_by_target = normal_cdf(target_pick - 0.5, adp, deviation)
    still_available = max(1 - gone_now, 0.001)
    return min(max((gone_by_target - gone_now) / still_available, 0.0), 1.0)


def user_roster_counts(draft: DraftSession) -> dict[str, int]:
    counts: dict[str, int] = {}
    for pick in draft.picks:
        if (
            pick.position is not None
            and team_for_pick(pick.pick_number, draft.team_count) == draft.draft_position
        ):
            counts[pick.position] = counts.get(pick.position, 0) + 1
    return counts


def roster_fit(
    position: str,
    counts: dict[str, int],
    roster_config: dict[str, int],
    current_round: int,
) -> tuple[float, str, bool]:
    config_key = POSITION_CONFIG_KEYS.get(position)
    if config_key is None:
        return 50.0, "neutral roster fit", False

    configured_slots = roster_config.get(config_key, 0)
    position_count = counts.get(position, 0)

    if position in {"DST", "K"}:
        if configured_slots == 0 or position_count >= configured_slots:
            return 0.0, f"{position} slot already filled", True

        total_rounds = max(sum(roster_config.values()), 1)
        special_teams_round = max(total_rounds - 1, 1)
        if current_round < special_teams_round:
            return 5.0, f"wait until round {special_teams_round} for {position}", False
        return 90.0, f"open {position} starter slot", False

    if position_count < configured_slots:
        return 90.0, f"fills open {position} starter slot", False

    core_starter_open = any(
        counts.get(core_position, 0) < roster_config.get(POSITION_CONFIG_KEYS[core_position], 0)
        for core_position in ("QB", "RB", "WR", "TE")
    )

    if position in FLEX_POSITIONS:
        flex_slots = roster_config.get("flex", 0)
        flex_filled = flex_slots_filled(counts, roster_config)
        if flex_filled < flex_slots:
            return 76.0, "fills open flex slot", False
        fit_score = 20.0 if core_starter_open else 55.0
        return fit_score, f"adds {position} bench depth", False

    fit_score = 10.0 if core_starter_open else 25.0
    return fit_score, f"backup {position}; starter already filled", False


def _build_adp_fallback(
    session: Session,
    draft: DraftSession,
    limit: int = 80,
) -> dict[str, Any] | None:
    latest_snapshot = session.scalar(
        select(func.max(AdpSnapshot.fetched_at)).where(
            AdpSnapshot.scoring_format == draft.scoring_format,
            AdpSnapshot.team_count == draft.team_count,
        )
    )
    if latest_snapshot is None:
        return None

    rows = session.execute(
        select(Player, AdpSnapshot)
        .join(AdpSnapshot, AdpSnapshot.player_id == Player.id)
        .where(
            AdpSnapshot.scoring_format == draft.scoring_format,
            AdpSnapshot.team_count == draft.team_count,
            AdpSnapshot.fetched_at == latest_snapshot,
        )
        .order_by(AdpSnapshot.adp)
    ).all()

    drafted_names = {pick.player_name.casefold() for pick in draft.picks}
    available = [
        (player, adp) for player, adp in rows if player.name.casefold() not in drafted_names
    ]
    current_pick = len(draft.picks) + 1
    current_team_slot = team_for_pick(current_pick, draft.team_count)
    next_user_pick = next_pick_for_team(
        current_pick,
        draft.team_count,
        draft.draft_position,
    )
    is_user_turn = current_team_slot == draft.draft_position
    availability_target_pick = (
        next_pick_for_team(current_pick + 1, draft.team_count, draft.draft_position)
        if is_user_turn
        else next_user_pick
    )
    current_round = ((current_pick - 1) // draft.team_count) + 1
    roster_counts = user_roster_counts(draft)
    total_rounds = max(sum(draft.roster_config.values()), 1)
    total_draft_picks = total_rounds * draft.team_count
    draft_complete = current_pick > total_draft_picks
    user_picks_made = sum(
        team_for_pick(pick.pick_number, draft.team_count) == draft.draft_position
        for pick in draft.picks
    )
    force_required_position = must_fill_required_slot(
        roster_counts,
        draft.roster_config,
        user_picks_made,
    )
    draft_progress = min((current_round - 1) / max(total_rounds - 1, 1), 1.0)
    roster_weight = 0.15 + (draft_progress * 0.3)
    market_weight = 1 - roster_weight

    next_position_adp: dict[int, float] = {}
    next_by_position: dict[str, float] = {}
    for player, adp in reversed(available):
        if player.position in next_by_position:
            next_position_adp[player.id] = next_by_position[player.position]
        next_by_position[player.position] = adp.adp

    recommendations = []
    for player, adp in available[: max(limit * 2, 160)]:
        fit_score, roster_reason, exclude = roster_fit(
            player.position,
            roster_counts,
            draft.roster_config,
            current_round,
        )
        if exclude:
            continue

        gone = probability_gone(
            adp.adp,
            adp.standard_deviation,
            current_pick,
            availability_target_pick,
        )
        tier_gap = min(max(next_position_adp.get(player.id, adp.adp) - adp.adp, 0), 12)
        market_score = min(max((201 - adp.adp) / 200 * 100, 0), 100)
        draft_value = next_user_pick - adp.adp
        location_score = min(max(50 + (draft_value * 4), 0), 100)
        availability = 1 - gone
        board_score = (market_score * market_weight) + (fit_score * roster_weight)
        pick_score = (board_score * 0.75) + (location_score * 0.25)
        if not is_user_turn:
            pick_score *= availability

        reason_parts = [roster_reason, f"market ADP {adp.adp:.1f}"]
        if tier_gap >= 3:
            reason_parts.append(f"{tier_gap:.1f}-pick positional tier gap")
        if draft_value >= 2:
            reason_parts.append(f"{draft_value:.1f} picks of value at your slot")
        if gone >= 0.5:
            reason_parts.append(f"{gone:.0%} chance to be gone by your next pick")

        recommendations.append(
            {
                "player_id": player.id,
                "name": player.name,
                "position": player.position,
                "nfl_team": player.nfl_team,
                "bye_week": player.bye_week,
                "adp": adp.adp,
                "sample_size": adp.sample_size,
                "probability_gone": gone,
                "draft_value": draft_value,
                "tier_gap": tier_gap,
                "score": board_score,
                "pick_score": pick_score,
                "reason": "; ".join(reason_parts),
                "_fills_required_slot": fills_required_slot(
                    player.position,
                    roster_counts,
                    draft.roster_config,
                ),
            }
        )

    big_board = sorted(recommendations, key=lambda row: (-row["score"], row["adp"]))
    pick_targets = (
        []
        if draft_complete
        else sorted(
            (
                row
                for row in recommendations
                if not force_required_position or row["_fills_required_slot"]
            ),
            key=lambda row: (-row["pick_score"], row["adp"]),
        )
    )
    for row in recommendations:
        row.pop("_fills_required_slot")

    return {
        "source": "ADP fallback: Fantasy Football Calculator 2026 ADP + ESPN kicker ADP",
        "data_as_of": latest_snapshot,
        "methodology": f"ADP FALLBACK (not VORP): no usable projection basket exists. The board recalculates after every pick. In round {current_round}, its weights are {market_weight:.0%} market quality and {roster_weight:.0%} roster fit. Pick targets use ADP-based timing and estimated availability. Filled D/ST and kicker slots are excluded, and both positions are suppressed until the final two roster rounds.",
        "current_pick": current_pick,
        "current_team_slot": current_team_slot,
        "is_user_turn": is_user_turn,
        "draft_complete": draft_complete,
        "next_user_pick": next_user_pick,
        "availability_target_pick": availability_target_pick,
        "recommendations": big_board[:limit],
        "pick_targets": pick_targets[:limit],
        "source_reliability": [],
        "projection_mode": False,
    }


def _has_open_lineup_slot(
    position: str,
    counts: dict[str, int],
    roster_config: dict[str, int],
) -> bool:
    config_key = POSITION_CONFIG_KEYS.get(position)
    if config_key is None:
        return False
    if counts.get(position, 0) < roster_config.get(config_key, 0):
        return True
    return (
        position in FLEX_POSITIONS
        and flex_slots_filled(counts, roster_config) < roster_config.get("flex", 0)
    )


def _pick_eligible(
    position: str,
    counts: dict[str, int],
    roster_config: dict[str, int],
    current_round: int,
) -> bool:
    config_key = POSITION_CONFIG_KEYS.get(position)
    if config_key is None or roster_config.get(config_key, 0) == 0:
        return False
    if position in {"K", "DST"}:
        if counts.get(position, 0) >= roster_config.get(config_key, 0):
            return False
        total_rounds = max(sum(roster_config.values()), 1)
        if current_round < max(total_rounds - 1, 1):
            return False
    return True


def _marginal_roster_value(
    player: dict[str, Any],
    counts: dict[str, int],
    roster_config: dict[str, int],
) -> float:
    """Value projected starting-lineup gains before optional bench depth."""

    open_positions = any(
        _has_open_lineup_slot(position, counts, roster_config)
        for position in POSITION_CONFIG_KEYS
    )
    if open_positions and not _has_open_lineup_slot(
        player["position"], counts, roster_config
    ):
        return 0.0
    return max(float(player["vorp"]), 0.0) * float(player["confidence"])


def build_recommendations(
    session: Session,
    draft: DraftSession,
    limit: int = 80,
) -> dict[str, Any] | None:
    projection_data = load_latest_projection_consensus(
        session,
        draft.scoring_format,
        draft.team_count,
    )
    if projection_data is None:
        return _build_adp_fallback(session, draft, limit)

    latest_snapshot = session.scalar(
        select(func.max(AdpSnapshot.fetched_at)).where(
            AdpSnapshot.scoring_format == draft.scoring_format,
            AdpSnapshot.team_count == draft.team_count,
        )
    )
    if latest_snapshot is None:
        return None
    adp_rows = session.execute(
        select(Player, AdpSnapshot)
        .join(AdpSnapshot, AdpSnapshot.player_id == Player.id)
        .where(
            AdpSnapshot.scoring_format == draft.scoring_format,
            AdpSnapshot.team_count == draft.team_count,
            AdpSnapshot.fetched_at == latest_snapshot,
        )
    ).all()
    adp_by_name = {
        normalize_player_name(player.name): (player, snapshot)
        for player, snapshot in adp_rows
    }
    replacement = compute_replacement_baselines(
        projection_data["consensus"],
        draft.team_count,
        draft.roster_config,
    )
    consensus = add_vorp(projection_data["consensus"], replacement)
    drafted_names = {normalize_player_name(pick.player_name) for pick in draft.picks}
    candidates = []
    for projection in consensus:
        normalized_name = projection["normalized_name"]
        if normalized_name in drafted_names or normalized_name not in adp_by_name:
            continue
        player, adp = adp_by_name[normalized_name]
        candidates.append({**projection, "player": player, "adp_snapshot": adp})

    current_pick = len(draft.picks) + 1
    current_team_slot = team_for_pick(current_pick, draft.team_count)
    is_user_turn = current_team_slot == draft.draft_position
    next_user_pick = next_pick_for_team(current_pick, draft.team_count, draft.draft_position)
    selection_pick = current_pick if is_user_turn else next_user_pick
    following_user_pick = next_pick_for_team(
        selection_pick + 1,
        draft.team_count,
        draft.draft_position,
    )
    availability_target_pick = following_user_pick if is_user_turn else next_user_pick
    current_round = ((current_pick - 1) // draft.team_count) + 1
    total_rounds = max(sum(draft.roster_config.values()), 1)
    draft_complete = current_pick > total_rounds * draft.team_count
    roster_counts = user_roster_counts(draft)
    user_picks_made = sum(
        team_for_pick(pick.pick_number, draft.team_count) == draft.draft_position
        for pick in draft.picks
    )
    force_required_position = must_fill_required_slot(
        roster_counts,
        draft.roster_config,
        user_picks_made,
    )

    recommendations = []
    for candidate in candidates:
        player = candidate["player"]
        adp = candidate["adp_snapshot"]
        gone = probability_gone(
            adp.adp,
            adp.standard_deviation,
            current_pick,
            selection_pick,
        )
        candidate_available = 1.0 if is_user_turn else 1.0 - gone
        candidate_counts = dict(roster_counts)
        candidate_counts[player.position] = candidate_counts.get(player.position, 0) + 1
        complement_required = must_fill_required_slot(
            candidate_counts,
            draft.roster_config,
            user_picks_made + 1,
        )
        complements = []
        complement_names = []
        for complement in candidates:
            complement_player = complement["player"]
            if complement_player.id == player.id or not _pick_eligible(
                complement_player.position,
                candidate_counts,
                draft.roster_config,
                current_round + 1,
            ):
                continue
            if complement_required and not fills_required_slot(
                complement_player.position,
                candidate_counts,
                draft.roster_config,
            ):
                continue
            complement_adp = complement["adp_snapshot"]
            available_probability = 1.0 - probability_gone(
                complement_adp.adp,
                complement_adp.standard_deviation,
                selection_pick,
                following_user_pick,
            )
            complement_value = _marginal_roster_value(
                complement,
                candidate_counts,
                draft.roster_config,
            )
            complements.append((complement_value, available_probability))
            complement_names.append(
                (
                    complement_value * available_probability,
                    complement_player.name,
                    available_probability,
                )
            )
        candidate_value = _marginal_roster_value(
            candidate,
            roster_counts,
            draft.roster_config,
        )
        pair_value = expected_two_pick_value(
            candidate_value,
            candidate_available,
            complements,
        )
        best_complement = max(complement_names, default=None)
        reason_parts = [
            f"{candidate['vorp']:.1f} VORP",
            f"{candidate['confidence']:.0%} projection confidence",
            f"market ADP {adp.adp:.1f} used only for availability",
        ]
        if best_complement is not None:
            reason_parts.append(
                f"best following-turn complement {best_complement[1]} "
                f"({best_complement[2]:.0%} available)"
            )
        recommendations.append(
            {
                "player_id": player.id,
                "name": player.name,
                "position": player.position,
                "nfl_team": player.nfl_team,
                "bye_week": player.bye_week,
                "adp": adp.adp,
                "sample_size": adp.sample_size,
                "probability_gone": gone,
                "draft_value": selection_pick - adp.adp,
                "tier_gap": 0.0,
                "score": candidate["vorp"],
                "pick_score": pair_value,
                "reason": "; ".join(reason_parts),
                "projected_points": candidate["projected_points"],
                "replacement_points": candidate["replacement_points"],
                "vorp": candidate["vorp"],
                "confidence": candidate["confidence"],
                "source_count": candidate["source_count"],
                "source_contributions": candidate["source_contributions"],
                "_fills_required_slot": fills_required_slot(
                    player.position,
                    roster_counts,
                    draft.roster_config,
                ),
                "_pick_eligible": _pick_eligible(
                    player.position,
                    roster_counts,
                    draft.roster_config,
                    current_round,
                ),
            }
        )

    big_board = sorted(recommendations, key=lambda row: (-row["vorp"], -row["confidence"]))
    pick_targets = (
        []
        if draft_complete
        else sorted(
            (
                row
                for row in recommendations
                if row["_pick_eligible"]
                and (not force_required_position or row["_fills_required_slot"])
            ),
            key=lambda row: (-row["pick_score"], -row["vorp"]),
        )
    )
    for row in recommendations:
        row.pop("_fills_required_slot")
        row.pop("_pick_eligible")
    return {
        "source": "Projection consensus with reliability-weighted VORP",
        "data_as_of": max(latest_snapshot, projection_data["fetched_at"]),
        "methodology": (
            "Projection-backed MVP: the big board ranks consensus points above a "
            "league-configured positional replacement baseline. Pick targets maximize "
            "confidence-adjusted expected value across the target and best likely "
            "following-turn complement; ADP is used only to estimate availability. "
            "Flex replacement demand is allocated 40% RB, 50% WR, and 10% TE. "
            "This is not a validated win-probability model."
        ),
        "projection_mode": True,
        "source_reliability": projection_data["source_reliability"],
        "current_pick": current_pick,
        "current_team_slot": current_team_slot,
        "is_user_turn": is_user_turn,
        "draft_complete": draft_complete,
        "next_user_pick": next_user_pick,
        "availability_target_pick": availability_target_pick,
        "recommendations": big_board[:limit],
        "pick_targets": pick_targets[:limit],
    }
