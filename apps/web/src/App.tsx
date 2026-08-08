import { type FormEvent, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  createDraft,
  deleteDraft,
  type DraftCreate,
  type DraftSession,
  listDrafts,
  type PickCreate,
  recordPick,
  simulateToMyPick,
  type SimulationSource,
  undoLatestPick,
  updateDraftPosition,
} from './api/drafts'
import { getHealth } from './api/health'
import {
  getRecommendations,
  type PlayerRecommendation,
  refreshRankings,
} from './api/rankings'
import './App.css'

const scoringLabels = {
  standard: 'Standard',
  half_ppr: 'Half PPR',
  ppr: 'Full PPR',
} as const

const rosterSlotLabels = {
  qb: 'QB',
  rb: 'RB',
  wr: 'WR',
  te: 'TE',
  flex: 'Flex',
  dst: 'D/ST',
  k: 'K',
  bench: 'Bench',
} as const

function teamForPick(pickNumber: number, teamCount: number): number {
  const round = Math.floor((pickNumber - 1) / teamCount) + 1
  const offset = (pickNumber - 1) % teamCount
  return round % 2 === 1 ? offset + 1 : teamCount - offset
}

function nextPickForTeam(
  currentPick: number,
  teamCount: number,
  teamSlot: number,
): number {
  for (
    let pickNumber = currentPick;
    pickNumber <= currentPick + teamCount * 2;
    pickNumber += 1
  ) {
    if (teamForPick(pickNumber, teamCount) === teamSlot) {
      return pickNumber
    }
  }
  return currentPick
}

function App() {
  const queryClient = useQueryClient()
  const [selectedDraftId, setSelectedDraftId] = useState<number | null>(null)
  const [draftForm, setDraftForm] = useState<DraftCreate>({
    name: '',
    platform: 'manual',
    team_count: 12,
    draft_position: 1,
    scoring_preset: 'espn',
    scoring_format: 'ppr',
    roster_config: {
      qb: 1,
      rb: 2,
      wr: 2,
      te: 1,
      flex: 1,
      dst: 1,
      k: 1,
      bench: 6,
    },
  })
  const [simulationSource, setSimulationSource] =
    useState<SimulationSource>('espn')
  const [boardView, setBoardView] = useState<'targets' | 'overall'>('targets')
  const [pickForm, setPickForm] = useState<PickCreate>({
    player_name: '',
    position: null,
  })

  const health = useQuery({
    queryKey: ['health'],
    queryFn: getHealth,
    retry: 1,
  })
  const draftsQuery = useQuery({
    queryKey: ['drafts'],
    queryFn: listDrafts,
  })

  const updateDraft = (updatedDraft: DraftSession) => {
    queryClient.setQueryData<DraftSession[]>(['drafts'], (drafts = []) =>
      drafts.map((draft) =>
        draft.id === updatedDraft.id ? updatedDraft : draft,
      ),
    )
  }

  const createDraftMutation = useMutation({
    mutationFn: createDraft,
    onSuccess: (draft) => {
      queryClient.setQueryData<DraftSession[]>(['drafts'], (drafts = []) => [
        draft,
        ...drafts,
      ])
      setSelectedDraftId(draft.id)
      setDraftForm((current) => ({ ...current, name: '' }))
    },
  })
  const recordPickMutation = useMutation({
    mutationFn: ({ draftId, pick }: { draftId: number; pick: PickCreate }) =>
      recordPick(draftId, pick),
    onSuccess: (draft) => {
      updateDraft(draft)
      setPickForm({ player_name: '', position: null })
      queryClient.invalidateQueries({
        queryKey: ['recommendations', 'v7', draft.id],
      })
    },
  })
  const undoPickMutation = useMutation({
    mutationFn: undoLatestPick,
    onSuccess: (_, draftId) => {
      queryClient.setQueryData<DraftSession[]>(['drafts'], (drafts = []) =>
        drafts.map((draft) =>
          draft.id === draftId
            ? { ...draft, picks: draft.picks.slice(0, -1) }
            : draft,
        ),
      )
      queryClient.invalidateQueries({
        queryKey: ['recommendations', 'v7', draftId],
      })
    },
  })
  const updatePositionMutation = useMutation({
    mutationFn: ({
      draftId,
      position,
    }: {
      draftId: number
      position: number
    }) => updateDraftPosition(draftId, position),
    onSuccess: (draft) => {
      updateDraft(draft)
      queryClient.invalidateQueries({
        queryKey: ['recommendations', 'v7', draft.id],
      })
    },
  })
  const deleteDraftMutation = useMutation({
    mutationFn: deleteDraft,
    onSuccess: (_, draftId) => {
      queryClient.setQueryData<DraftSession[]>(['drafts'], (drafts = []) =>
        drafts.filter((draft) => draft.id !== draftId),
      )
      if (selectedDraftId === draftId) {
        setSelectedDraftId(null)
      }
      queryClient.removeQueries({
        queryKey: ['recommendations', 'v7', draftId],
      })
    },
  })
  const simulationMutation = useMutation({
    mutationFn: ({
      draftId,
      source,
    }: {
      draftId: number
      source: SimulationSource
    }) => simulateToMyPick(draftId, source),
    onSuccess: ({ draft }) => {
      updateDraft(draft)
      queryClient.invalidateQueries({
        queryKey: ['recommendations', 'v7', draft.id],
      })
    },
  })

  const drafts = draftsQuery.data ?? []
  const selectedDraft =
    drafts.find((draft) => draft.id === selectedDraftId) ?? drafts[0]
  const draftStatus = selectedDraft
    ? (() => {
        const currentPick = selectedDraft.picks.length + 1
        const round = Math.floor((currentPick - 1) / selectedDraft.team_count) + 1
        const pickInRound =
          ((currentPick - 1) % selectedDraft.team_count) + 1
        const teamOnClock = teamForPick(
          currentPick,
          selectedDraft.team_count,
        )
        const nextUserPick = nextPickForTeam(
          currentPick,
          selectedDraft.team_count,
          selectedDraft.draft_position,
        )
        const totalRounds = Object.values(selectedDraft.roster_config).reduce(
          (total, slots) => total + slots,
          0,
        )
        const draftComplete =
          currentPick > totalRounds * selectedDraft.team_count

        return {
          currentPick,
          round,
          pickInRound,
          teamOnClock,
          nextUserPick,
          picksUntilUser: nextUserPick - currentPick,
          isUserTurn: teamOnClock === selectedDraft.draft_position,
          draftComplete,
          totalRounds,
        }
      })()
    : null
  const recommendationsQuery = useQuery({
    queryKey: ['recommendations', 'v7', selectedDraft?.id],
    queryFn: () => getRecommendations(selectedDraft!.id),
    enabled: Boolean(selectedDraft),
    retry: false,
  })

  const refreshRankingsMutation = useMutation({
    mutationFn: () =>
      refreshRankings(
        selectedDraft!.scoring_format,
        selectedDraft!.team_count,
      ),
    onSuccess: () => {
      queryClient.invalidateQueries({
        queryKey: ['recommendations', 'v7', selectedDraft?.id],
      })
    },
  })
  const pickTarget = recommendationsQuery.data?.pick_targets?.[0]
  const boardPlayers =
    boardView === 'targets'
      ? recommendationsQuery.data?.pick_targets
      : recommendationsQuery.data?.recommendations

  const connectionLabel = health.isPending
    ? 'Connecting'
    : health.isSuccess
      ? 'API and database connected'
      : 'Backend unavailable'

  const handleCreateDraft = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    createDraftMutation.mutate(draftForm)
  }

  const handleRecordPick = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (!selectedDraft) return
    recordPickMutation.mutate({ draftId: selectedDraft.id, pick: pickForm })
  }

  const handleBoardPick = (player: PlayerRecommendation) => {
    if (!selectedDraft) return
    recordPickMutation.mutate({
      draftId: selectedDraft.id,
      pick: {
        player_name: player.name,
        position: player.position as PickCreate['position'],
      },
    })
  }

  return (
    <main className="app-shell">
      <header className="app-header">
        <a className="wordmark" href="/" aria-label="Ordinal home">
          OR<span>D</span>INAL
        </a>
        <div
          className={`connection ${health.isSuccess ? 'connected' : ''}`}
          role="status"
        >
          <span aria-hidden="true" />
          {connectionLabel}
        </div>
      </header>

      <section className="page-heading">
        <div>
          <p className="eyebrow">Draft command center</p>
          <h1>Your draft rooms</h1>
        </div>
        <p>
          Create a league-specific session, track picks, and return to it at
          any time.
        </p>
      </section>

      <section className="workspace">
        <aside className="sidebar">
          <form className="panel create-draft" onSubmit={handleCreateDraft}>
            <div className="panel-heading">
              <span>New session</span>
              <strong>+</strong>
            </div>
            <label>
              League name
              <input
                required
                maxLength={100}
                placeholder="Sunday League"
                value={draftForm.name}
                onChange={(event) =>
                  setDraftForm({ ...draftForm, name: event.target.value })
                }
              />
            </label>
            <div className="form-row">
              <label>
                Platform
                <select
                  value={draftForm.platform}
                  onChange={(event) =>
                    setDraftForm({
                      ...draftForm,
                      platform: event.target.value as DraftCreate['platform'],
                    })
                  }
                >
                  <option value="manual">Manual</option>
                  <option value="yahoo">Yahoo</option>
                  <option value="espn">ESPN</option>
                </select>
              </label>
              <label>
                Teams
                <input
                  type="number"
                  min={4}
                  max={32}
                  value={draftForm.team_count}
                  onChange={(event) => {
                    const teamCount = Number(event.target.value)
                    setDraftForm({
                      ...draftForm,
                      team_count: teamCount,
                      draft_position: Math.min(
                        draftForm.draft_position,
                        teamCount,
                      ),
                    })
                  }}
                />
              </label>
            </div>
            <div className="slot-picker">
              <span>Your draft position</span>
              <div>
                {Array.from(
                  { length: draftForm.team_count },
                  (_, index) => index + 1,
                ).map((position) => (
                  <button
                    className={
                      draftForm.draft_position === position ? 'selected' : ''
                    }
                    key={position}
                    onClick={() =>
                      setDraftForm({
                        ...draftForm,
                        draft_position: position,
                      })
                    }
                    type="button"
                  >
                    {position}
                  </button>
                ))}
              </div>
            </div>
            <label>
              Scoring
              <select
                value={draftForm.scoring_format}
                onChange={(event) =>
                  setDraftForm({
                    ...draftForm,
                    scoring_format: event.target
                      .value as DraftCreate['scoring_format'],
                  })
                }
              >
                <option value="standard">Standard</option>
                <option value="half_ppr">Half PPR</option>
                <option value="ppr">Full PPR</option>
              </select>
            </label>
            <div className="roster-config">
              <span>ESPN roster slots</span>
              <div>
                {(
                  Object.entries(rosterSlotLabels) as Array<
                    [
                      keyof DraftCreate['roster_config'],
                      (typeof rosterSlotLabels)[keyof typeof rosterSlotLabels],
                    ]
                  >
                ).map(([slot, label]) => (
                  <label key={slot}>
                    {label}
                    <input
                      max={slot === 'bench' ? 20 : 8}
                      min={0}
                      type="number"
                      value={draftForm.roster_config[slot]}
                      onChange={(event) =>
                        setDraftForm({
                          ...draftForm,
                          roster_config: {
                            ...draftForm.roster_config,
                            [slot]: Number(event.target.value),
                          },
                        })
                      }
                    />
                  </label>
                ))}
              </div>
            </div>
            <button
              className="primary-button"
              disabled={createDraftMutation.isPending}
              type="submit"
            >
              {createDraftMutation.isPending ? 'Creating…' : 'Create draft'}
            </button>
          </form>

          <div className="session-list">
            <p className="section-label">Saved sessions</p>
            {drafts.map((draft) => (
              <div
                className={`session-card ${
                  selectedDraft?.id === draft.id ? 'active' : ''
                }`}
                key={draft.id}
              >
                <button
                  onClick={() => setSelectedDraftId(draft.id)}
                  type="button"
                >
                  <span>{draft.name}</span>
                  <small>
                    {draft.platform} · {draft.team_count} teams · slot{' '}
                    {draft.draft_position} · {draft.picks.length} picks
                  </small>
                </button>
                <button
                  aria-label={`Delete ${draft.name}`}
                  className="delete-session"
                  disabled={deleteDraftMutation.isPending}
                  onClick={() => deleteDraftMutation.mutate(draft.id)}
                  type="button"
                >
                  Delete
                </button>
              </div>
            ))}
            {draftsQuery.isPending && <p className="muted">Loading drafts…</p>}
            {!draftsQuery.isPending && drafts.length === 0 && (
              <p className="muted">No sessions yet.</p>
            )}
          </div>
        </aside>

        <div className="draft-room panel">
          {selectedDraft ? (
            <>
              <div className="draft-header">
                <div>
                  <p className="section-label">Active draft</p>
                  <h2>{selectedDraft.name}</h2>
                  <div className="metadata">
                    <span>{selectedDraft.platform}</span>
                    <span>{selectedDraft.team_count} teams</span>
                    <span>
                      ESPN · {scoringLabels[selectedDraft.scoring_format]}
                    </span>
                    <span>{selectedDraft.roster_config.bench} bench</span>
                  </div>
                  <label className="active-slot">
                    Your draft position
                    <select
                      disabled={updatePositionMutation.isPending}
                      value={selectedDraft.draft_position}
                      onChange={(event) =>
                        updatePositionMutation.mutate({
                          draftId: selectedDraft.id,
                          position: Number(event.target.value),
                        })
                      }
                    >
                      {Array.from(
                        { length: selectedDraft.team_count },
                        (_, index) => index + 1,
                      ).map((position) => (
                        <option key={position} value={position}>
                          Slot {position}
                        </option>
                      ))}
                    </select>
                  </label>
                </div>
              </div>

              {draftStatus && (
                <section
                  className={`draft-status ${
                    draftStatus.isUserTurn && !draftStatus.draftComplete
                      ? 'user-on-clock'
                      : ''
                  }`}
                  role="status"
                >
                  <div className="status-message">
                    <small>
                      {draftStatus.isUserTurn
                        ? draftStatus.draftComplete
                          ? 'Final roster'
                          : 'Action required'
                        : draftStatus.draftComplete
                          ? 'Final roster'
                          : 'Draft in progress'}
                    </small>
                    <strong>
                      {draftStatus.draftComplete
                        ? 'Draft complete'
                        : draftStatus.isUserTurn
                        ? "You're on the clock"
                        : `Team ${draftStatus.teamOnClock} is on the clock`}
                    </strong>
                    <span>
                      {draftStatus.draftComplete
                        ? `${draftStatus.totalRounds} rounds completed`
                        : `Round ${draftStatus.round}, pick ${draftStatus.pickInRound}`}
                    </span>
                  </div>
                  <div className="status-metrics">
                    <div>
                      <small>Overall pick</small>
                      <strong>#{draftStatus.currentPick}</strong>
                    </div>
                    <div>
                      <small>Your slot</small>
                      <strong>#{selectedDraft.draft_position}</strong>
                    </div>
                    <div>
                      <small>Your next pick</small>
                      <strong>#{draftStatus.nextUserPick}</strong>
                    </div>
                    <div>
                      <small>Picks until you</small>
                      <strong>
                        {draftStatus.isUserTurn
                          ? draftStatus.draftComplete
                            ? '—'
                            : 'Now'
                          : draftStatus.picksUntilUser}
                      </strong>
                    </div>
                  </div>
                  <div className="simulation-controls">
                    <label>
                      Opponent autopick order
                      <select
                        disabled={simulationMutation.isPending}
                        value={simulationSource}
                        onChange={(event) =>
                          setSimulationSource(
                            event.target.value as SimulationSource,
                          )
                        }
                      >
                        <option value="espn">ESPN default (live)</option>
                        <option value="yahoo_proxy">
                          Yahoo proxy (market ADP)
                        </option>
                      </select>
                    </label>
                    <button
                      disabled={
                        draftStatus.isUserTurn ||
                        draftStatus.draftComplete ||
                        simulationMutation.isPending
                      }
                      onClick={() =>
                        simulationMutation.mutate({
                          draftId: selectedDraft.id,
                          source: simulationSource,
                        })
                      }
                      type="button"
                    >
                      {simulationMutation.isPending
                        ? 'Simulating…'
                        : 'Sim to my next pick'}
                    </button>
                    <small>
                      {simulationMutation.error
                        ? simulationMutation.error.message
                        : simulationSource === 'espn'
                          ? 'Uses ESPN’s current default draft-room rank.'
                          : 'Yahoo XRANK has no supported API; this uses imported market ADP as a transparent proxy.'}
                    </small>
                  </div>
                </section>
              )}

              <form className="pick-form" onSubmit={handleRecordPick}>
                <label>
                  Player selected
                  <input
                    required
                    maxLength={100}
                    placeholder="Enter a player name"
                    value={pickForm.player_name}
                    onChange={(event) =>
                      setPickForm({
                        ...pickForm,
                        player_name: event.target.value,
                      })
                    }
                  />
                </label>
                <label>
                  Position
                  <select
                    value={pickForm.position ?? ''}
                    onChange={(event) =>
                      setPickForm({
                        ...pickForm,
                        position:
                          (event.target.value as PickCreate['position']) ||
                          null,
                      })
                    }
                  >
                    <option value="">—</option>
                    <option value="QB">QB</option>
                    <option value="RB">RB</option>
                    <option value="WR">WR</option>
                    <option value="TE">TE</option>
                    <option value="K">K</option>
                    <option value="DST">DST</option>
                  </select>
                </label>
                <button
                  className="primary-button"
                  disabled={
                    recordPickMutation.isPending || draftStatus?.draftComplete
                  }
                  type="submit"
                >
                  Record pick
                </button>
              </form>

              <section className="big-board">
                <div className="board-heading">
                  <div>
                    <p className="section-label">Available player board</p>
                    <h3>
                      {boardView === 'targets'
                        ? 'Best picks now'
                        : 'Overall big board'}
                    </h3>
                  </div>
                  <div className="board-actions">
                    <div className="view-toggle">
                      <button
                        className={boardView === 'targets' ? 'selected' : ''}
                        onClick={() => setBoardView('targets')}
                        type="button"
                      >
                        Best picks now
                      </button>
                      <button
                        className={boardView === 'overall' ? 'selected' : ''}
                        onClick={() => setBoardView('overall')}
                        type="button"
                      >
                        Overall board
                      </button>
                    </div>
                    <button
                      className="refresh-button"
                      disabled={refreshRankingsMutation.isPending}
                      onClick={() => refreshRankingsMutation.mutate()}
                      type="button"
                    >
                      {refreshRankingsMutation.isPending
                        ? 'Refreshing…'
                        : 'Refresh 2026 data'}
                    </button>
                  </div>
                </div>

                {recommendationsQuery.isError && (
                  <div className="board-notice">
                    <strong>Real player data is not loaded for this format.</strong>
                    <span>
                      Refresh the public 2026 ADP feed to build this board.
                    </span>
                  </div>
                )}

                {recommendationsQuery.isPending && selectedDraft && (
                  <p className="muted">Loading recommendation board…</p>
                )}

                {recommendationsQuery.data && (
                  <>
                    {pickTarget ? (
                      <div className="recommendation-callout">
                        <div
                          className={`position-chip position-${pickTarget.position.toLowerCase()}`}
                        >
                          {pickTarget.position}
                        </div>
                        <div>
                          <small>
                            {recommendationsQuery.data.is_user_turn
                              ? 'On the clock — top recommendation'
                              : `Likely target at pick ${recommendationsQuery.data.next_user_pick}`}
                          </small>
                          <strong>{pickTarget.name}</strong>
                          <p>{pickTarget.reason}</p>
                        </div>
                        <div className="recommendation-score">
                          <span>
                            {recommendationsQuery.data.projection_mode
                              ? '2-pick value'
                              : 'Pick score'}
                          </span>
                          <strong>{pickTarget.pick_score.toFixed(1)}</strong>
                        </div>
                      </div>
                    ) : (
                      <div className="board-notice">
                        <strong>Draft complete</strong>
                        <span>
                          All configured roster rounds have been filled.
                        </span>
                      </div>
                    )}

                    <div className="board-disclaimer">
                      {recommendationsQuery.data.methodology}
                    </div>

                    {recommendationsQuery.data.source_reliability.length > 0 && (
                      <div className="model-evidence">
                        <div>
                          <strong>Source weights learned from 2025 results</strong>
                          <span>
                            Rank correlation is measured within position; higher
                            is better.
                          </span>
                        </div>
                        <div>
                          {recommendationsQuery.data.source_reliability.map(
                            (source) => (
                              <span key={source.source}>
                                <strong>{source.source.toUpperCase()}</strong>
                                {(source.weight * 100).toFixed(0)}% weight · ρ{' '}
                                {source.rank_correlation.toFixed(2)} · n=
                                {source.sample_size}
                              </span>
                            ),
                          )}
                        </div>
                      </div>
                    )}

                    <div className="board-table">
                      <div className="board-row board-columns">
                        <span>Rank</span>
                        <span>Player</span>
                        <span>Pos</span>
                        <span>Team</span>
                        <span>ADP</span>
                        <span>Projected</span>
                        <span>VORP</span>
                        <span>Confidence</span>
                        <span>
                          Gone by #{recommendationsQuery.data.availability_target_pick}
                        </span>
                        <span>
                          {recommendationsQuery.data.projection_mode
                            ? boardView === 'targets'
                              ? '2-pick value'
                              : 'VORP'
                            : boardView === 'targets'
                              ? 'Pick score'
                              : 'Board score'}
                        </span>
                        <span />
                      </div>
                      {boardPlayers
                        ?.slice(0, 40)
                        .map((player, index) => (
                          <button
                            className="board-row player-row"
                            disabled={recordPickMutation.isPending}
                            key={player.player_id}
                            onClick={() => handleBoardPick(player)}
                            type="button"
                          >
                            <span>{index + 1}</span>
                            <strong>{player.name}</strong>
                            <span
                              className={`position-chip position-${player.position.toLowerCase()}`}
                            >
                              {player.position}
                            </span>
                            <span>{player.nfl_team ?? 'FA'}</span>
                            <span>{player.adp.toFixed(1)}</span>
                            <span
                              title={`${player.source_count} projection sources`}
                            >
                              {player.projected_points?.toFixed(1) ?? '—'}
                            </span>
                            <span
                              className={
                                (player.vorp ?? 0) > 0 ? 'positive-value' : ''
                              }
                            >
                              {player.vorp == null
                                ? '—'
                                : `${player.vorp >= 0 ? '+' : ''}${player.vorp.toFixed(1)}`}
                            </span>
                            <span>
                              {player.confidence == null
                                ? '—'
                                : `${(player.confidence * 100).toFixed(0)}%`}
                            </span>
                            <span>
                              {(player.probability_gone * 100).toFixed(0)}%
                            </span>
                            <span>
                              {(boardView === 'targets'
                                ? player.pick_score
                                : player.score
                              ).toFixed(1)}
                            </span>
                            <span className="row-action">Draft</span>
                          </button>
                        ))}
                    </div>
                  </>
                )}
              </section>

              <section className="rosters">
                <div className="rosters-heading">
                  <div>
                    <p className="section-label">League rosters</p>
                    <h3>Your team and the field</h3>
                  </div>
                  <span>Your roster is highlighted</span>
                </div>
                <div className="roster-grid">
                  {Array.from(
                    { length: selectedDraft.team_count },
                    (_, index) => index + 1,
                  ).map((teamSlot) => {
                    const roster = selectedDraft.picks.filter(
                      (pick) =>
                        teamForPick(
                          pick.pick_number,
                          selectedDraft.team_count,
                        ) === teamSlot,
                    )
                    const isUser = teamSlot === selectedDraft.draft_position

                    return (
                      <article
                        className={`roster-card ${isUser ? 'user-roster' : ''}`}
                        key={teamSlot}
                      >
                        <header>
                          <div>
                            <strong>
                              {isUser ? 'My roster' : `Team ${teamSlot}`}
                            </strong>
                            <small>Draft slot {teamSlot}</small>
                          </div>
                          <span>{roster.length}</span>
                        </header>
                        {roster.length === 0 ? (
                          <p>No players drafted</p>
                        ) : (
                          <ul>
                            {roster.map((pick) => (
                              <li key={pick.id}>
                                <span
                                  className={`position-chip position-${pick.position?.toLowerCase()}`}
                                >
                                  {pick.position ?? '—'}
                                </span>
                                <strong>{pick.player_name}</strong>
                                <small>#{pick.pick_number}</small>
                              </li>
                            ))}
                          </ul>
                        )}
                      </article>
                    )
                  })}
                </div>
              </section>

              <div className="pick-history">
                <div className="history-heading">
                  <p className="section-label">Pick history</p>
                  <button
                    disabled={
                      selectedDraft.picks.length === 0 ||
                      undoPickMutation.isPending
                    }
                    onClick={() => undoPickMutation.mutate(selectedDraft.id)}
                    type="button"
                  >
                    Undo latest
                  </button>
                </div>
                {selectedDraft.picks.length === 0 ? (
                  <div className="empty-state">
                    <span>01</span>
                    <p>Record the first selection to begin this draft.</p>
                  </div>
                ) : (
                  <ol>
                    {[...selectedDraft.picks].reverse().map((pick) => (
                      <li key={pick.id}>
                        <span>{String(pick.pick_number).padStart(2, '0')}</span>
                        <strong>{pick.player_name}</strong>
                        <small>{pick.position ?? '—'}</small>
                      </li>
                    ))}
                  </ol>
                )}
              </div>
            </>
          ) : (
            <div className="empty-room">
              <span>ORDINAL / DRAFT</span>
              <h2>Create your first draft session</h2>
              <p>
                Your league configuration and every recorded pick will persist
                locally in SQLite.
              </p>
            </div>
          )}
        </div>
      </section>
    </main>
  )
}

export default App
