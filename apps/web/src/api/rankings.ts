import type { ScoringFormat } from './drafts'

export type PlayerRecommendation = {
  player_id: number
  name: string
  position: string
  nfl_team: string | null
  bye_week: number | null
  adp: number
  sample_size: number | null
  probability_gone: number
  draft_value: number
  tier_gap: number
  score: number
  pick_score: number
  reason: string
  projected_points: number | null
  replacement_points: number | null
  vorp: number | null
  confidence: number | null
  source_count: number
  source_contributions: Array<{
    source: string
    implied_points: number
    weight: number
  }>
}

export type RecommendationBoard = {
  source: string
  data_as_of: string
  methodology: string
  current_pick: number
  current_team_slot: number
  is_user_turn: boolean
  draft_complete: boolean
  next_user_pick: number
  availability_target_pick: number
  projection_mode: boolean
  source_reliability: Array<{
    source: string
    weight: number
    sample_size: number
    rank_correlation: number
    mean_absolute_rank_error: number
    evaluated_season: number
  }>
  recommendations: PlayerRecommendation[]
  pick_targets: PlayerRecommendation[]
}

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...options,
    headers: {
      'Content-Type': 'application/json',
      ...options?.headers,
    },
  })

  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as {
      detail?: string
    } | null
    throw new Error(body?.detail ?? `Request failed with status ${response.status}`)
  }

  return response.json() as Promise<T>
}

export function getRecommendations(
  draftId: number,
): Promise<RecommendationBoard> {
  return request(`/api/drafts/${draftId}/recommendations`)
}

export function refreshRankings(
  scoringFormat: ScoringFormat,
  teamCount: number,
): Promise<{
  imported_players: number
  projection_signals: number
  reliability_metrics: number
  fetched_at: string
  source: string
}> {
  return request('/api/rankings/refresh', {
    method: 'POST',
    body: JSON.stringify({
      scoring_format: scoringFormat,
      team_count: teamCount,
    }),
  })
}
