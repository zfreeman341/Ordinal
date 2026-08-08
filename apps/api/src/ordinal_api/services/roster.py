POSITION_CONFIG_KEYS = {
    "QB": "qb",
    "RB": "rb",
    "WR": "wr",
    "TE": "te",
    "DST": "dst",
    "K": "k",
}
FLEX_POSITIONS = {"RB", "WR", "TE"}


def flex_slots_filled(
    counts: dict[str, int],
    roster_config: dict[str, int],
) -> int:
    return min(
        sum(
            max(
                counts.get(position, 0) - roster_config.get(POSITION_CONFIG_KEYS[position], 0),
                0,
            )
            for position in FLEX_POSITIONS
        ),
        roster_config.get("flex", 0),
    )


def missing_required_slot_count(
    counts: dict[str, int],
    roster_config: dict[str, int],
) -> int:
    direct_missing = sum(
        max(roster_config.get(config_key, 0) - counts.get(position, 0), 0)
        for position, config_key in POSITION_CONFIG_KEYS.items()
    )
    flex_missing = max(
        roster_config.get("flex", 0) - flex_slots_filled(counts, roster_config),
        0,
    )
    return direct_missing + flex_missing


def fills_required_slot(
    position: str,
    counts: dict[str, int],
    roster_config: dict[str, int],
) -> bool:
    config_key = POSITION_CONFIG_KEYS.get(position)
    if config_key is None:
        return False

    if counts.get(position, 0) < roster_config.get(config_key, 0):
        return True

    return position in FLEX_POSITIONS and flex_slots_filled(
        counts, roster_config
    ) < roster_config.get("flex", 0)


def must_fill_required_slot(
    counts: dict[str, int],
    roster_config: dict[str, int],
    picks_made: int,
) -> bool:
    remaining_picks = max(sum(roster_config.values()) - picks_made, 0)
    missing_slots = missing_required_slot_count(counts, roster_config)
    return missing_slots > 0 and remaining_picks <= missing_slots
