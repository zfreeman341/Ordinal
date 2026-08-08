# ADR 003: Reliability-weighted projection consensus and VORP

## Status

Accepted

## Context

ADP answers when a player is usually selected, not how many fantasy points the
player is expected to score or how much that production exceeds an available
replacement. Using ADP as both player quality and draft timing caused circular
recommendations and could overvalue whichever source happened to drive the
simulated opponents.

Ordinal also needs to combine sources without treating every source as equally
accurate or double-counting correlated signals.

## Decision

Separate player value from market timing:

- Player value comes from a scoring-adjusted projection consensus.
- Draft timing and estimated availability come from ADP distributions.
- Each source signal is stored with its provenance and snapshot timestamp.
- Source weights are learned from prior-season, within-position rank
  correlation and rank error. Positive evidence scores are normalized across
  available sources.
- ESPN projections and ESPN rank are treated as one correlated source family.
- ADP-only sources are mapped onto the position-specific projected-points curve
  before weighted consensus.
- Replacement levels are calculated from team count and configured starter
  demand. Flex demand is allocated 40% RB, 50% WR, and 10% TE.
- The overall board ranks value over replacement (VORP).
- Pick targets maximize confidence-adjusted expected value across the current
  selection and the best likely complementary player at the user's following
  turn.

The initial reproducible basket is:

- ESPN public projection payload, explicitly labeled experimental because the
  endpoint is undocumented
- Fantasy Football Calculator scoring-specific ADP
- MyFantasyLeague's official public ADP API

When projection signals are unavailable, Ordinal falls back to a prominently
labeled ADP heuristic and does not describe that result as VORP.

## Consequences

- A source cannot gain influence merely by publishing more correlated fields.
- Historical accuracy is evidence for weighting, not a guarantee of future
  performance.
- One prior season is a small calibration sample. More seasons and
  out-of-sample strategy evaluation are required before claiming improved win
  probability.
- Undocumented ESPN access can break and must remain replaceable by a licensed
  projection adapter or authorized import.
- Name-based cross-source matching remains a known limitation until canonical
  GSIS identity resolution is implemented.
