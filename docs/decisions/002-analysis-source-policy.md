# ADR 002: Evidence-backed analysis sources

## Status

Accepted

## Context

Ordinal needs frequently refreshed projections, rankings, ADP, injuries, and
analyst opinion. Public availability does not necessarily permit automated
collection or AI processing, and consensus products often contain overlapping
experts that would be double-counted by a naive average.

## Decision

Use official APIs, documented exports, and explicitly authorized user imports.
Do not scrape protected ranking pages, private feeds, authenticated draft rooms,
or podcast content whose terms prohibit automated or AI use.

Keep quantitative and qualitative evidence separate:

- Quantitative inputs include scoring-adjusted projections, normalized expert
  ranks, ADP distributions, injuries, and depth-chart data.
- Qualitative inputs are claim-level analyst observations with source,
  timestamp, review state, and confidence.
- Qualitative evidence may explain or adjust uncertainty, but its direct effect
  on a recommendation is capped at 5%.
- Every board version records the exact input snapshots and model version.

The target ranking basket is accuracy-weighted and renormalized around the
sources currently available through an authorized path. Correlated sources are
discounted rather than counted independently.

Podcast automation is metadata-first. Full text may be processed only with
publisher permission, a licensed feed, or a user-authorized transcript.

## Initial source stack

- Identity, rosters, and schedules: nflverse with GSIS as the preferred
  external identifier
- ADP: MyFantasyLeague real drafts and Fantasy Football Calculator mocks
- Projections and consensus: licensed FantasyPros API plus authorized exports
- Experimental projection fallback: ESPN's public player payload, isolated
  behind an adapter and visibly labeled undocumented
- Injuries: MyFantasyLeague with explicit freshness warnings
- Yahoo picks: official OAuth API
- ESPN picks: manual during the draft, unsupported endpoint only for labeled
  post-draft reconciliation

## Consequences

- The initial setup may require personal subscriptions or API access.
- Missing sources reduce confidence but do not stop the board; eligible weights
  are renormalized and displayed.
- Source adapters must retain provenance, freshness, and licensing metadata.
- Ordinal can explain recommendations and reproduce historical board versions.
- Some high-reputation analysis remains metadata-only until processing rights
  are established.
