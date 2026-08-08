export type Platform = 'manual' | 'yahoo' | 'espn'
export type ScoringFormat = 'standard' | 'half_ppr' | 'ppr'
export type Position = 'QB' | 'RB' | 'WR' | 'TE' | 'K' | 'DST'
export type SimulationSource = 'espn' | 'yahoo_proxy'

export type RosterConfig = {
  qb: number
  rb: number
  wr: number
  te: number
  flex: number
  dst: number
  k: number
  bench: number
}

export type DraftPick = {
  id: number
  pick_number: number
  player_name: string
  position: Position | null
  source: string
  created_at: string
}

export type DraftSession = {
  id: number
  name: string
  platform: Platform
  team_count: number
  draft_position: number
  scoring_preset: 'espn'
  scoring_format: ScoringFormat
  roster_config: RosterConfig
  created_at: string
  picks: DraftPick[]
}

export type DraftCreate = Pick<
  DraftSession,
  | 'name'
  | 'platform'
  | 'team_count'
  | 'draft_position'
  | 'scoring_preset'
  | 'scoring_format'
  | 'roster_config'
>

export type PickCreate = {
  player_name: string
  position: Position | null
}

export type SimulationResponse = {
  simulated_picks: number
  source_description: string
  draft: DraftSession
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
    const errorBody = (await response.json().catch(() => null)) as {
      detail?: string
    } | null
    throw new Error(
      errorBody?.detail ?? `Request failed with status ${response.status}`,
    )
  }

  if (response.status === 204) {
    return undefined as T
  }

  return response.json() as Promise<T>
}

export function listDrafts(): Promise<DraftSession[]> {
  return request('/api/drafts')
}

export function createDraft(payload: DraftCreate): Promise<DraftSession> {
  return request('/api/drafts', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function recordPick(
  draftId: number,
  payload: PickCreate,
): Promise<DraftSession> {
  return request(`/api/drafts/${draftId}/picks`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function updateDraftPosition(
  draftId: number,
  draftPosition: number,
): Promise<DraftSession> {
  return request(`/api/drafts/${draftId}/position`, {
    method: 'PATCH',
    body: JSON.stringify({ draft_position: draftPosition }),
  })
}

export function deleteDraft(draftId: number): Promise<void> {
  return request(`/api/drafts/${draftId}`, {
    method: 'DELETE',
  })
}

export function undoLatestPick(draftId: number): Promise<void> {
  return request(`/api/drafts/${draftId}/picks/latest`, {
    method: 'DELETE',
  })
}

export function simulateToMyPick(
  draftId: number,
  source: SimulationSource,
): Promise<SimulationResponse> {
  return request(`/api/drafts/${draftId}/simulate-to-my-pick`, {
    method: 'POST',
    body: JSON.stringify({ source }),
  })
}
