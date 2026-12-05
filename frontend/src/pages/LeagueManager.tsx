import { useEffect, useState } from 'react'
import {
  advanceLeagueWeek,
  autofillRosters,
  deleteLeague,
  getLeagueDetail,
  getTeamRoster,
  invitePlayer,
  randomizeSchedule,
  removeMember,
  searchAvailablePlayers,
  setTeamRosterSlot,
  syncLeagueCurrentWeek,
  syncNflPlayers,
  updateLeague,
} from '../api/client'
import { POSITIONS } from '../store/leagues'
import type {
  ApiError,
  AvailablePlayer,
  LeagueDetail,
  LeagueMember,
  Position,
  TeamRosterResponse,
} from '../types'

interface Props {
  leagueId: string
  onBack: () => void
  onChanged: () => void
}

function RosterEditor({
  leagueId,
  member,
  onDone,
}: {
  leagueId: string
  member: LeagueMember
  onDone: () => void
}) {
  const [roster, setRoster] = useState<TeamRosterResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const [activeSlot, setActiveSlot] = useState<string | null>(null)
  const [query, setQuery] = useState('')
  const [results, setResults] = useState<AvailablePlayer[]>([])
  const [searching, setSearching] = useState(false)

  const teamId = member.team_id!

  const loadRoster = () => {
    setLoading(true)
    getTeamRoster(leagueId, teamId)
      .then((data) => {
        setRoster(data)
        setErr(null)
      })
      .catch((e: ApiError) => setErr(e.body?.error || e.message))
      .finally(() => setLoading(false))
  }

  useEffect(() => {
    loadRoster()
  }, [leagueId, teamId])

  useEffect(() => {
    if (!activeSlot) return
    let live = true
    setSearching(true)
    const timer = setTimeout(() => {
      searchAvailablePlayers(leagueId, activeSlot, query)
        .then((res) => live && setResults(res.players))
        .catch((e: ApiError) => live && setErr(e.body?.error || e.message))
        .finally(() => live && setSearching(false))
    }, 150)
    return () => {
      live = false
      clearTimeout(timer)
    }
  }, [leagueId, activeSlot, query])

  const assign = async (slotCode: string, playerId: string | null) => {
    setErr(null)
    setMsg(null)
    try {
      const res = await setTeamRosterSlot(leagueId, teamId, slotCode, playerId)
      setMsg(res.message)
      setActiveSlot(null)
      setQuery('')
      loadRoster()
    } catch (e) {
      const apiErr = e as ApiError
      setErr(apiErr.body?.error || apiErr.message)
    }
  }

  const autofillTeam = async () => {
    setErr(null)
    setMsg(null)
    try {
      const res = await autofillRosters(leagueId, teamId, false)
      setMsg(res.message)
      loadRoster()
    } catch (e) {
      const apiErr = e as ApiError
      setErr(apiErr.body?.error || apiErr.message)
    }
  }

  return (
    <div className="panel-box">
      <div className="section-top">
        <div>
          <h3>Edit Roster &mdash; {member.team_name || member.player_id}</h3>
          <p className="sub">
            Click any position slot to search players. Already-rostered players in this league cannot be added twice.
          </p>
        </div>
        <div className="inline">
          <button className="cta small" type="button" onClick={autofillTeam}>
            Autofill Empty Slots
          </button>
          <button className="logout" type="button" onClick={onDone}>
            Done Editing
          </button>
        </div>
      </div>

      {msg && <p className="sub ok-msg">{msg}</p>}
      {err && <p className="sub err">{err}</p>}
      {loading && <p className="sub">Loading roster slots…</p>}

      {roster && (
        <div className="slot-list">
          {roster.slots.map((slot) => {
            const isOpen = activeSlot === slot.code
            return (
              <div className="slot-item" key={slot.code}>
                <div className="row">
                  <span className="pos">{slot.code}</span>
                  <div className="grow">
                    {slot.player ? (
                      <>
                        <strong>{slot.player.name}</strong>
                        <div className="sub">
                          {slot.player.position}
                          {slot.player.nfl_team ? ` · ${slot.player.nfl_team}` : ''}
                          {slot.player.college ? ` · ${slot.player.college}` : ''}
                        </div>
                      </>
                    ) : (
                      <span className="sub">Empty ({slot.eligible.join(' / ')})</span>
                    )}
                  </div>
                  <button
                    className="cta small"
                    type="button"
                    onClick={() => {
                      setActiveSlot(isOpen ? null : slot.code)
                      setQuery('')
                    }}
                  >
                    {isOpen ? 'Close' : slot.player ? 'Change' : 'Search & Add'}
                  </button>
                  {slot.player && (
                    <button className="logout" type="button" onClick={() => assign(slot.code, null)}>
                      Clear
                    </button>
                  )}
                </div>

                {isOpen && (
                  <div className="slot-search">
                    <input
                      autoFocus
                      placeholder={`Search ${slot.eligible.join('/')} players by name, NFL team, or college...`}
                      value={query}
                      onChange={(e) => setQuery(e.target.value)}
                    />
                    {searching && <p className="sub">Searching players…</p>}
                    <div className="search-results">
                      {!searching && results.length === 0 && (
                        <p className="sub">No matching players found.</p>
                      )}
                      {results.map((p) => {
                        const takenHere = p.rostered_by?.team_id === teamId && p.rostered_by?.slot_code === slot.code
                        const blocked = p.is_rostered && !takenHere
                        return (
                          <div className={'search-row' + (blocked ? ' blocked' : '')} key={p.id}>
                            <span className="pos">{p.position}</span>
                            <div className="grow">
                              <strong>{p.name}</strong>
                              <span className="sub">
                                {' '}
                                {p.nfl_team || ''} {p.college ? `· ${p.college}` : ''}
                              </span>
                            </div>
                            {blocked ? (
                              <span className="tag pending">
                                Rostered ({p.rostered_by?.team_name})
                              </span>
                            ) : takenHere ? (
                              <span className="tag">In Slot</span>
                            ) : (
                              <button className="cta small" type="button" onClick={() => assign(slot.code, p.id)}>
                                Add
                              </button>
                            )}
                          </div>
                        )
                      })}
                    </div>
                  </div>
                )}
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}

export default function LeagueManager({ leagueId, onBack, onChanged }: Props) {
  const [league, setLeague] = useState<LeagueDetail | null>(null)
  const [nameDraft, setNameDraft] = useState('')
  const [seasonDraft, setSeasonDraft] = useState(2026)
  const [multsDraft, setMultsDraft] = useState<Record<Position, number>>({
    QB: 1,
    RB: 1,
    WR: 1,
    TE: 1,
    K: 1,
    DEF: 1,
  })
  const [inviteInput, setInviteInput] = useState('')
  const [editingMember, setEditingMember] = useState<LeagueMember | null>(null)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)

  const load = () => {
    setLoading(true)
    getLeagueDetail(leagueId)
      .then((data) => {
        setLeague(data)
        setNameDraft(data.name)
        setSeasonDraft(data.season)
        setMultsDraft(data.multipliers)
        setErr(null)
      })
      .catch((e: ApiError) => setErr(e.body?.error || e.message))
      .finally(() => setLoading(false))
  }

  useEffect(() => {
    load()
  }, [leagueId])

  const saveSettings = async (e: React.FormEvent) => {
    e.preventDefault()
    setErr(null)
    setMsg(null)
    setBusy(true)
    try {
      await updateLeague(leagueId, { name: nameDraft.trim(), season: seasonDraft, multipliers: multsDraft })
      setMsg('League settings & multipliers saved.')
      onChanged()
      load()
    } catch (e) {
      const apiErr = e as ApiError
      setErr(apiErr.body?.error || apiErr.message)
    } finally {
      setBusy(false)
    }
  }

  const handleInvite = async (e: React.FormEvent) => {
    e.preventDefault()
    setErr(null)
    setMsg(null)
    if (!inviteInput.trim()) return
    setBusy(true)
    try {
      const res = await invitePlayer(leagueId, inviteInput.trim())
      setInviteInput('')
      setMsg(res.message)
      onChanged()
      load()
    } catch (e) {
      const apiErr = e as ApiError
      setErr(apiErr.body?.error || apiErr.message)
    } finally {
      setBusy(false)
    }
  }

  const handleKick = async (memberId: number) => {
    setErr(null)
    setMsg(null)
    setBusy(true)
    try {
      await removeMember(leagueId, memberId)
      setMsg('Member removed.')
      onChanged()
      load()
    } catch (e) {
      const apiErr = e as ApiError
      setErr(apiErr.body?.error || apiErr.message)
    } finally {
      setBusy(false)
    }
  }

  const handleAdvanceWeek = async () => {
    setErr(null)
    setMsg(null)
    setBusy(true)
    try {
      const res = await advanceLeagueWeek(leagueId)
      setMsg(res.message)
      onChanged()
      load()
    } catch (e) {
      const apiErr = e as ApiError
      setErr(apiErr.body?.error || apiErr.message)
    } finally {
      setBusy(false)
    }
  }

  const handleRandomizeSchedule = async () => {
    setErr(null)
    setMsg(null)
    setBusy(true)
    try {
      const res = await randomizeSchedule(leagueId)
      setMsg(res.message)
      load()
    } catch (e) {
      const apiErr = e as ApiError
      setErr(apiErr.body?.error || apiErr.message)
    } finally {
      setBusy(false)
    }
  }

  const handleSyncPlayers = async () => {
    setErr(null)
    setMsg(null)
    setBusy(true)
    try {
      const res = await syncNflPlayers(false)
      setMsg(`${res.message} (${res.synced} players + 32 defenses, ${res.api_calls_made} API call).`)
      load()
    } catch (e) {
      const apiErr = e as ApiError
      setErr(apiErr.body?.message || apiErr.body?.error || apiErr.message)
    } finally {
      setBusy(false)
    }
  }

  const handleSyncWeek = async () => {
    setErr(null)
    setMsg(null)
    setBusy(true)
    try {
      const res = await syncLeagueCurrentWeek(leagueId, false)
      setMsg(res.message)
      onChanged()
      load()
    } catch (e) {
      const apiErr = e as ApiError
      setErr(apiErr.body?.message || apiErr.body?.error || apiErr.message)
    } finally {
      setBusy(false)
    }
  }

  const handleSeasonChange = async (newSeason: number) => {
    setSeasonDraft(newSeason)
    setErr(null)
    setMsg(null)
    setBusy(true)
    try {
      await updateLeague(leagueId, { season: newSeason })
      setMsg(`League season updated to ${newSeason}.`)
      onChanged()
      load()
    } catch (e) {
      const apiErr = e as ApiError
      setErr(apiErr.body?.error || apiErr.message)
    } finally {
      setBusy(false)
    }
  }

  const handleAutofillAll = async () => {
    setErr(null)
    setMsg(null)
    setBusy(true)
    try {
      const res = await autofillRosters(leagueId)
      setMsg(res.message)
      onChanged()
      load()
    } catch (e) {
      const apiErr = e as ApiError
      setErr(apiErr.body?.error || apiErr.message)
    } finally {
      setBusy(false)
    }
  }

  const handleDeleteLeague = async () => {
    if (!league) return
    if (
      !window.confirm(
        `Permanently delete "${league.name}"? This removes all teams, rosters, and matchups in this league.`,
      )
    ) {
      return
    }
    setErr(null)
    setMsg(null)
    setBusy(true)
    try {
      await deleteLeague(league.id)
      onChanged()
      onBack()
    } catch (e) {
      const apiErr = e as ApiError
      setErr(apiErr.body?.error || apiErr.message)
      setBusy(false)
    }
  }

  const setMult = (pos: Position, v: number) => {
    setMultsDraft((prev) => ({
      ...prev,
      [pos]: Number.isFinite(v) ? Math.min(5, Math.max(0, v)) : 1,
    }))
  }

  if (loading && !league) {
    return (
      <section className="card wide">
        <button className="logout" onClick={onBack}>&larr; Back to Leagues</button>
        <p className="sub">Loading league manager…</p>
      </section>
    )
  }

  if (!league) {
    return (
      <section className="card wide">
        <button className="logout" onClick={onBack}>&larr; Back to Leagues</button>
        <p className="sub err">{err || 'League not found.'}</p>
      </section>
    )
  }

  return (
    <section className="card wide">
      <button className="logout" onClick={onBack}>&larr; Back to Leagues</button>
      <div className="section-top mgr-title">
        <div>
          <h2>League Manager &mdash; {league.name}</h2>
          <p className="sub">
            {league.id} &middot; Season {league.season} &middot;{' '}
            <strong>{league.is_active ? `Current Week: ${league.current_week}` : 'Season Complete'}</strong>
            {' · '}
            {league.matchup_count} scheduled matchups
          </p>
        </div>
        <div className="inline">
          <button className="logout" onClick={handleRandomizeSchedule} disabled={busy}>
            Randomize Schedule
          </button>
          <button className="cta small" onClick={handleAdvanceWeek} disabled={busy || !league.is_active}>
            {league.is_active ? `Advance Season → Week ${league.current_week + 1}` : 'Season Complete'}
          </button>
        </div>
      </div>

      {msg && <p className="sub ok-msg">{msg}</p>}
      {err && <p className="sub err">{err}</p>}

      <div className="panel-box">
        <div className="section-top">
          <div>
            <h3>Season Progression &amp; Tank01 Sync (Test Mode)</h3>
            <p className="sub">
              Advancing preserves all past weeks&apos; matchup scores &amp; stats in the DB, swaps active{' '}
              <code>nfl_games</code> to the next week, pulls new raw stats from Tank01, and scores the new matchups.
            </p>
          </div>
          {league.monthly_usage && (
            <span className="tag">
              Tank01 Quota: {league.monthly_usage.requests_used}/{league.monthly_usage.monthly_limit} (
              {league.monthly_usage.month_key})
            </span>
          )}
        </div>

        <div className="season-stats-row">
          <div>
            <span className="sub">NFL Season</span>
            <div>
              <select
                className="select-input"
                value={seasonDraft}
                disabled={busy}
                onChange={(e) => handleSeasonChange(Number(e.target.value))}
              >
                <option value={2024}>2024</option>
                <option value={2025}>2025</option>
                <option value={2026}>2026</option>
              </select>
            </div>
          </div>
          <div>
            <span className="sub">Active NFL Games in DB</span>
            <div>
              <strong>{league.active_nfl_games?.length ?? 0}</strong> games (Week {league.current_week})
            </div>
          </div>
          <div>
            <span className="sub">Weeks Stored in DB</span>
            <div>
              <strong>
                {league.synced_weeks && league.synced_weeks.length > 0
                  ? league.synced_weeks.map((w) => `W${w}`).join(', ')
                  : 'None yet (simulated)'}
              </strong>
            </div>
          </div>
        </div>

        <div className="inline" style={{ marginTop: 12, flexWrap: 'wrap' }}>
          <button className="logout" type="button" onClick={handleSyncPlayers} disabled={busy}>
            Sync NFL Players
          </button>
          <button className="logout" type="button" onClick={handleSyncWeek} disabled={busy || !league.is_active}>
            Pull &amp; Score Week {league.current_week}
          </button>
          <button className="cta small" type="button" onClick={handleAdvanceWeek} disabled={busy || !league.is_active}>
            {league.is_active ? `Advance Season → Week ${league.current_week + 1}` : 'Season Complete'}
          </button>
        </div>
      </div>

      {editingMember && (
        <RosterEditor
          leagueId={league.id}
          member={editingMember}
          onDone={() => {
            setEditingMember(null)
            load()
          }}
        />
      )}

      <div className="section-top">
        <h3>Players &amp; Invites ({league.members.length})</h3>
        <button className="cta small" type="button" onClick={handleAutofillAll} disabled={busy}>
          Autofill All Rosters
        </button>
      </div>
      <form className="inline" onSubmit={handleInvite}>
        <input
          placeholder="Add player by Player ID (e.g. P-ABC123) or username"
          value={inviteInput}
          onChange={(e) => setInviteInput(e.target.value)}
        />
        <button className="cta small" type="submit" disabled={busy}>
          Add Player
        </button>
      </form>
      <p className="sub">
        Added players start as <strong>Pending</strong>. Once they accept and pick their team name &amp; coach, you can edit their roster.
      </p>

      {league.members.map((m) => {
        const isAdminRow = m.user_id === league.admin_user_id
        return (
          <div className="row" key={m.id}>
            <div className="grow">
              <strong>{m.team_name || m.username || m.player_id}</strong>
              <div className="sub">
                <span className="pid">{m.player_id}</span>
                {m.username ? ` · @${m.username}` : ''}
                {m.coach ? ` · Coach: ${m.coach.name}` : ''}
              </div>
            </div>
            {m.status === 'PENDING' ? (
              <span className="tag pending">Pending</span>
            ) : (
              <span className="tag ok">Accepted</span>
            )}
            {m.status === 'ACCEPTED' && m.team_id && (
              <button className="cta small" type="button" onClick={() => setEditingMember(m)}>
                Edit Roster
              </button>
            )}
            {!isAdminRow && (
              <button className="logout" type="button" onClick={() => handleKick(m.id)} disabled={busy}>
                {m.status === 'PENDING' ? 'Cancel' : 'Kick'}
              </button>
            )}
          </div>
        )
      })}

      <form onSubmit={saveSettings}>
        <h3>League Name &amp; Scoring Multipliers</h3>
        <label className="field">
          League Name
          <input value={nameDraft} onChange={(e) => setNameDraft(e.target.value)} />
        </label>
        <p className="sub">Applied league-wide per position. 1.00 = normal scoring.</p>
        <div className="mult-grid">
          {POSITIONS.map((p) => (
            <label className="field" key={p}>
              {p}
              <input
                type="number"
                step={0.05}
                min={0}
                max={5}
                value={multsDraft[p]}
                onChange={(e) => setMult(p, parseFloat(e.target.value))}
              />
            </label>
          ))}
        </div>
        <div className="actions-end" style={{ marginTop: 14 }}>
          <button className="cta small" type="submit" disabled={busy}>
            Save League Settings
          </button>
        </div>
      </form>

      <div className="panel-box">
        <div className="section-top">
          <div>
            <h3 style={{ color: 'var(--red)', margin: 0 }}>Danger Zone</h3>
            <p className="sub" style={{ margin: '4px 0 0' }}>
              Permanently delete this league along with its teams, rosters, and matchups.
            </p>
          </div>
          <button className="logout danger" type="button" onClick={handleDeleteLeague} disabled={busy}>
            Delete League
          </button>
        </div>
      </div>
    </section>
  )
}
