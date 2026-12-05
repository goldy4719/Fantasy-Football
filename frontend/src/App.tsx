import type React from 'react'
import { useState, useEffect, useCallback } from 'react'
import {
  advanceLeagueWeek,
  getCurrentMatchup,
  getLeagueSchedule,
  getMatchupById,
  getMyAccount,
  getStadium,
  getTeamRoster,
  getTriviaQuestion,
  listLeagues,
  loginAccount,
  setStoredUserId,
  getStoredUserId,
  submitTrivia,
  syncLeagueCurrentWeek,
  updateTeam,
  upgradeStadium,
} from './api/client'
import { getSupabaseClient, loadAuthConfig } from './api/supabase'
import type {
  Account,
  ApiError,
  AuthConfig,
  CurrentMatchup,
  LeagueSummary,
  MatchupTeam,
  RosterEntry,
  ScheduleItem,
  TeamRosterResponse,
  TriviaQuestion,
  TriviaResult,
} from './types'
import Leagues from './pages/Leagues'
import LeagueManager from './pages/LeagueManager'
import CoachHome from './pages/CoachHome'
import AccountPage from './pages/Account'
import ManageTeam from './pages/ManageTeam'

function useApi<T>(fn: () => Promise<T>, deps: unknown[] = []) {
  const [state, setState] = useState<{ data: T | null; error: Error | null; loading: boolean }>({
    data: null,
    error: null,
    loading: true,
  })
  const [tick, setTick] = useState(0)
  useEffect(() => {
    let live = true
    setState((s) => ({ ...s, loading: true }))
    fn()
      .then((data) => live && setState({ data, error: null, loading: false }))
      .catch((error) => live && setState({ data: null, error, loading: false }))
    return () => {
      live = false
    }
  }, [...deps, tick])
  return { ...state, reload: () => setTick((t) => t + 1) }
}

const Status = ({ loading, error }: { loading: boolean; error: Error | null }) =>
  loading ? <p className="sub">Loading…</p> : error ? <p className="sub err">Error: {error.message}</p> : null

/* ---------- Point Breakdown Modal ---------- */
function PointBreakdownModal({
  player,
  teamName,
  week,
  onClose,
}: {
  player: RosterEntry
  teamName: string
  week: number
  onClose: () => void
}) {
  const bd = player.score_breakdown
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <div className="section-top">
          <div>
            <span className="pos">{player.slot_code || player.position}</span>{' '}
            <strong style={{ fontSize: '1.15rem', marginLeft: 6 }}>{player.player_name}</strong>
            <div className="sub">
              {teamName} &middot; Week {week}
              {player.nfl_team ? ` · ${player.nfl_team}` : ''}
              {player.college ? ` · ${player.college}` : ''}
            </div>
          </div>
          <button className="logout" onClick={onClose}>Close</button>
        </div>

        <h3>Stat Breakdown</h3>
        {bd && bd.stats.length > 0 ? (
          <div className="bd-table">
            {bd.stats.map((s, idx) => (
              <div className="bd-row" key={idx}>
                <span className="grow">
                  {s.label}{' '}
                  <span className="sub">
                    ({s.value}
                    {s.unit ? ` ${s.unit}` : ''} &times; {s.rate})
                  </span>
                </span>
                <span className={s.points < 0 ? 'pts neg' : 'pts'}>
                  {s.points >= 0 ? `+${s.points.toFixed(2)}` : s.points.toFixed(2)}
                </span>
              </div>
            ))}
          </div>
        ) : (
          <p className="sub">Base score recorded directly from weekly performance.</p>
        )}

        <div className="bd-summary">
          <div className="bd-row">
            <span>Base Fantasy Points</span>
            <strong>{Number(bd?.base_score ?? player.base_score ?? 0).toFixed(2)}</strong>
          </div>
          <div className="bd-row">
            <span>League Position Multiplier</span>
            <span>&times;{Number(bd?.league_multiplier ?? 1).toFixed(2)}</span>
          </div>
          <div className="bd-row">
            <span>
              Coach Bonus {bd?.coach_name ? `(${bd.coach_name})` : '(None)'}
            </span>
            <span className={bd?.coach_applied ? 'ok-msg' : 'sub'}>
              {bd?.coach_applied ? `×${Number(bd.coach_multiplier).toFixed(2)}` : '×1.00 (no boost)'}
            </span>
          </div>
          <div className="bd-row">
            <span>Stadium Bonus (2 Trivia)</span>
            <span className={bd?.stadium_bonus_active ? 'ok-msg' : 'sub'}>
              {bd?.stadium_bonus_active ? '×1.05 (+5% Active)' : '×1.00 (Inactive)'}
            </span>
          </div>
          <div className="bd-row">
            <span>Player Attrition Shield (2 Trivia)</span>
            <span className={bd?.attrition_shield_active ? 'ok-msg' : 'err'}>
              {bd?.attrition_shield_active ? '×1.00 (Protected)' : '×0.95 (-5% Attrition Loss)'}
            </span>
          </div>
          <div className="bd-row total-row">
            <span>
              Final Score (Total &times;{Number(bd?.total_multiplier ?? player.multiplier ?? 1).toFixed(2)})
            </span>
            <strong className="total-inline">{Number(player.final_score ?? 0).toFixed(2)} pts</strong>
          </div>
        </div>
      </div>
    </div>
  )
}

/* ---------- Matchup Board (shared by My Team & Past Schedule Games) ---------- */
function TeamPanel({
  team,
  side,
  isMine,
  showHints,
  onInspectPlayer,
}: {
  team: MatchupTeam
  side: 'left' | 'right'
  isMine?: boolean
  showHints?: boolean
  onInspectPlayer: (p: RosterEntry, teamName: string) => void
}) {
  return (
    <section className={'team ' + side}>
      <div className="team-head">
        <div className="logo">{(team.name || 'T')[0].toUpperCase()}</div>
        <div>
          <h2>
            {team.name} {isMine && <span className="tag">You</span>}
          </h2>
          <div className="coach-line">
            {team.coach ? (
              <span className="coach-pill">
                Coach: <strong>{team.coach.name}</strong> ({team.coach.multiplier}x{' '}
                {team.coach.positions.join('/')})
              </span>
            ) : (
              <span className="sub">No coach selected</span>
            )}
          </div>
          <div className="badge-row">
            {team.stadium_bonus_active && <span className="tag ok">Stadium Bonus +5%</span>}
            {team.attrition_shield_active ? (
              <span className="tag ok">Attrition Shield</span>
            ) : (
              <span className="tag pending">Attrition -5%</span>
            )}
          </div>
        </div>
        <div className="total">{Number(team.score ?? 0).toFixed(1)}</div>
      </div>
      <ul className="players">
        {team.roster.length === 0 && (
          <li className="sub">No rostered players yet. League Manager can assign players via Edit Roster.</li>
        )}
        {team.roster.map((p) => (
          <li key={p.id}>
            <span className="pos">{p.slot_code || p.position}</span>
            <span className="pname">
              {p.player_name}
              <small>
                {p.position}
                {p.nfl_team ? ` · ${p.nfl_team}` : ''}
                {p.college ? ` · ${p.college}` : ''}
              </small>
            </span>
            <button
              type="button"
              className="pts-btn"
              title="Click for point breakdown"
              onClick={() => onInspectPlayer(p, team.name)}
            >
              {Number(p.final_score ?? 0).toFixed(1)}
              {showHints && <small>stats</small>}
            </button>
          </li>
        ))}
      </ul>
    </section>
  )
}

function MatchupBoard({
  data,
  showHints,
  bannerExtra,
}: {
  data: CurrentMatchup
  showHints?: boolean
  bannerExtra?: string
}) {
  const [inspecting, setInspecting] = useState<{ player: RosterEntry; teamName: string } | null>(null)
  return (
    <>
      <div className="banner">
        Week {data.week} Matchup &middot; {data.status}
        {bannerExtra ? ` · ${bannerExtra}` : ''}
      </div>
      {showHints && (
        <p className="sub center" style={{ marginTop: -8, marginBottom: 12 }}>
          Click any player&apos;s point total to see their full stat &amp; multiplier breakdown.
        </p>
      )}
      <div className="split">
        <TeamPanel
          team={data.home_team}
          side="left"
          isMine={data.my_team_id === data.home_team.id}
          showHints={showHints}
          onInspectPlayer={(player, teamName) => setInspecting({ player, teamName })}
        />
        <div className="vs">VS</div>
        <TeamPanel
          team={data.away_team}
          side="right"
          isMine={data.my_team_id === data.away_team.id}
          showHints={showHints}
          onInspectPlayer={(player, teamName) => setInspecting({ player, teamName })}
        />
      </div>
      {inspecting && (
        <PointBreakdownModal
          player={inspecting.player}
          teamName={inspecting.teamName}
          week={data.week}
          onClose={() => setInspecting(null)}
        />
      )}
    </>
  )
}

/* ---------- My Team Tab ---------- */
function MyTeam({ league, showHints }: { league: LeagueSummary; showHints: boolean }) {
  const { data, error, loading } = useApi(() => getCurrentMatchup(league.id), [league.id, league.current_week])
  const [fallbackRoster, setFallbackRoster] = useState<TeamRosterResponse | null>(null)

  useEffect(() => {
    if (error && league.team_id) {
      getTeamRoster(league.id, league.team_id)
        .then(setFallbackRoster)
        .catch(() => {})
    } else {
      setFallbackRoster(null)
    }
  }, [error, league.id, league.team_id])

  if (loading) return <Status loading={loading} error={null} />
  if (data) return <MatchupBoard data={data} showHints={showHints} />

  // Friendly view when a league doesn't have an opponent/matchup yet
  return (
    <section className="card wide">
      <div className="banner">Week {league.current_week} &mdash; {league.team_name || 'My Team'}</div>
      <div className="row">
        <div className="grow">
          <strong>{league.team_name}</strong>
          <div className="sub">
            {league.coach
              ? `Coach: ${league.coach.name} (${league.coach.multiplier}x ${league.coach.positions.join('/')})`
              : 'No coach selected'}
          </div>
        </div>
        <span className="tag pending">No Matchup Yet</span>
      </div>
      <p className="sub" style={{ marginTop: 12 }}>
        {error?.message || 'No matchup scheduled for this week yet. Invite players and randomize the schedule in Manage League.'}
      </p>
      {fallbackRoster && (
        <>
          <h3>Your Assigned Roster</h3>
          <ul className="players">
            {fallbackRoster.slots.map((s) => (
              <li key={s.code}>
                <span className="pos">{s.code}</span>
                <span className="pname">
                  {s.player ? s.player.name : <span className="sub">Empty ({s.eligible.join('/')})</span>}
                  {s.player && (
                    <small>
                      {s.player.position}
                      {s.player.nfl_team ? ` · ${s.player.nfl_team}` : ''}
                    </small>
                  )}
                </span>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  )
}

/* ---------- Schedule Tab (Past, Current, Upcoming + Clickable Matchups) ---------- */
function Schedule({ league, showHints }: { league: LeagueSummary; showHints: boolean }) {
  const { data, error, loading } = useApi(() => getLeagueSchedule(league.id), [league.id, league.current_week])
  const [selectedMatchupId, setSelectedMatchupId] = useState<string | null>(null)
  const [selectedDetail, setSelectedDetail] = useState<CurrentMatchup | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [detailErr, setDetailErr] = useState<string | null>(null)

  const openMatchup = (item: ScheduleItem) => {
    setSelectedMatchupId(item.matchup_id)
    setDetailLoading(true)
    setDetailErr(null)
    getMatchupById(item.matchup_id)
      .then((res) => setSelectedDetail({ ...res, my_team_id: data?.team_id || league.team_id }))
      .catch((e: ApiError) => setDetailErr(e.body?.error || e.message))
      .finally(() => setDetailLoading(false))
  }

  if (selectedMatchupId) {
    return (
      <div>
        <div style={{ marginBottom: 14 }}>
          <button
            className="logout"
            onClick={() => {
              setSelectedMatchupId(null)
              setSelectedDetail(null)
            }}
          >
            &larr; Back to Schedule
          </button>
        </div>
        {detailLoading && <p className="sub">Loading matchup details…</p>}
        {detailErr && <p className="sub err">{detailErr}</p>}
        {selectedDetail && <MatchupBoard data={selectedDetail} showHints={showHints} />}
      </div>
    )
  }

  if (!data) {
    return (
      <section className="card wide">
        <h2>Season Schedule</h2>
        <Status loading={loading} error={error} />
      </section>
    )
  }

  const pastGames = data.schedule.filter((s) => s.is_past)
  const currentGames = data.schedule.filter((s) => s.is_current)
  const upcomingGames = data.schedule.filter((s) => !s.is_past && !s.is_current)

  const renderRow = (s: ScheduleItem) => (
    <div
      key={s.matchup_id}
      className={
        'row schedule-click' +
        (s.is_current ? ' now' : '') +
        (s.is_past ? ' past-row' : '')
      }
      onClick={() => openMatchup(s)}
      role="button"
      tabIndex={0}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') openMatchup(s)
      }}
    >
      <span className="wk">Week {s.week}</span>
      <span className="grow">
        {s.is_home ? 'vs ' : '@ '}
        <strong>{s.opponent_name}</strong>
      </span>
      {s.is_past ? (
        <>
          <span className={'tag ' + (s.outcome === 'W' ? 'ok' : s.outcome === 'L' ? 'err-tag' : 'pending')}>
            {s.outcome || 'FINAL'}
          </span>
          <span className="pts">
            {s.my_score.toFixed(1)} &ndash; {s.opponent_score.toFixed(1)}
          </span>
          <span className="sub">View &rarr;</span>
        </>
      ) : s.is_current ? (
        <>
          <span className="tag">Current Week</span>
          <span className="pts">
            {s.my_score.toFixed(1)} &ndash; {s.opponent_score.toFixed(1)}
          </span>
          <span className="sub">View &rarr;</span>
        </>
      ) : (
        <span className="sub">Scheduled &middot; Click to preview</span>
      )}
    </div>
  )

  return (
    <section className="card wide">
      <h2>Season Schedule &mdash; Week {data.current_week}</h2>
      {data.schedule.length === 0 && (
        <p className="sub empty">
          No games scheduled yet. Add at least 2 accepted teams in Manage League to generate a randomized schedule.
        </p>
      )}

      {pastGames.length > 0 && (
        <>
          <h3>Past Games (Click to view matchup)</h3>
          {pastGames.map(renderRow)}
        </>
      )}

      {currentGames.length > 0 && (
        <>
          <h3>Current Week</h3>
          {currentGames.map(renderRow)}
        </>
      )}

      {upcomingGames.length > 0 && (
        <>
          <h3>Upcoming Schedule</h3>
          {upcomingGames.map(renderRow)}
        </>
      )}
    </section>
  )
}

/* ---------- Daily Trivia Tab ---------- */
function Trivia() {
  const { data: q, error, loading, reload } = useApi(getTriviaQuestion)
  const [result, setResult] = useState<TriviaResult | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)

  if (!q) {
    return (
      <section className="card">
        <h2>Daily Trivia</h2>
        <Status loading={loading} error={error} />
      </section>
    )
  }

  const alreadyAttempted = q.attempted || !!result
  const isCorrect = result ? result.is_correct : q.is_correct
  const correctIdx = result ? result.correct_option_index : q.correct_option_index
  const selectedIdx = result?.selected_option_index ?? q.selected_option_index
  const statusBanner = alreadyAttempted
    ? result?.status_message ||
      q.status_message ||
      (isCorrect ? 'Trivia answered correctly today' : 'Trivia answered incorrectly today')
    : null

  const answer = (i: number) => {
    if (alreadyAttempted || submitting) return
    setSubmitting(true)
    setErr(null)
    submitTrivia(q.id, i)
      .then((res) => {
        setResult(res)
        reload()
      })
      .catch((e: ApiError) => {
        if (e.body?.status_message) {
          setResult({
            is_correct: Boolean(e.body.is_correct),
            points_awarded: 0,
            correct_option_index: e.body.correct_option_index ?? -1,
            selected_option_index: e.body.selected_option_index,
            status_message: e.body.status_message,
          })
        } else {
          setErr(e.body?.error || e.message)
        }
      })
      .finally(() => setSubmitting(false))
  }

  return (
    <section className="card">
      <h2>Daily Trivia</h2>
      {statusBanner && (
        <div className={'trivia-banner ' + (isCorrect ? 'correct' : 'incorrect')}>
          <strong>{statusBanner}</strong>
          {isCorrect && (
            <span className="sub" style={{ color: 'inherit', opacity: 0.9 }}>
              {' '}
              &mdash; Earned 1 trivia credit ({q.points_reward} pts) to spend in Stadium!
            </span>
          )}
        </div>
      )}
      <p style={{ fontSize: '1.05rem' }}>{q.question}</p>
      <div className="options">
        {q.options.map((o, i) => {
          let cls = ''
          if (alreadyAttempted) {
            if (i === correctIdx) cls = 'active'
            else if (i === selectedIdx && !isCorrect) cls = 'wrong'
          }
          return (
            <button key={o} disabled={alreadyAttempted || submitting} className={cls} onClick={() => answer(i)}>
              {o}
            </button>
          )
        })}
      </div>
      {err && <p className="sub err">{err}</p>}
      <p className="sub">
        Each correct answer earns 1 trivia credit ({q.points_reward} pts). Spend 2 credits on Stadium Bonus or 2 credits on Player Attrition Shield.
      </p>
    </section>
  )
}

/* ---------- Stadium & Player Attrition (2 Trivia Questions Each) ---------- */
function Stadium({ league }: { league: LeagueSummary }) {
  const teamId = league.team_id
  const { data: st, error, loading, reload } = useApi(
    () => (teamId ? getStadium(teamId) : Promise.reject(new Error('No team found in this league'))),
    [teamId, league.current_week],
  )
  const [msg, setMsg] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  if (!st) {
    return (
      <section className="card">
        <h2>Home Stadium</h2>
        <Status loading={loading} error={error} />
      </section>
    )
  }

  const credits = st.trivia_credits ?? Math.floor((st.upgrade_points || 0) / 25)
  const stProg = st.stadium_trivia_progress ?? 0
  const stReq = st.stadium_trivia_required ?? 2
  const atProg = st.attrition_trivia_progress ?? 0
  const atReq = st.attrition_trivia_required ?? 2

  const spend = (type: 'STADIUM_BONUS' | 'ATTRITION_SHIELD') => {
    setBusy(true)
    setMsg(null)
    setErr(null)
    upgradeStadium(teamId!, type, 25)
      .then((res) => {
        setMsg(res.message)
        reload()
      })
      .catch((e: ApiError) => setErr(e.body?.error || e.message))
      .finally(() => setBusy(false))
  }

  return (
    <section className="card wide">
      <div className="section-top">
        <div>
          <h2>{st.stadium_name}</h2>
          <p className="sub">{st.team_name || league.team_name}</p>
        </div>
        <div className="credit-pill">
          <strong>{credits}</strong> Trivia Credit{credits === 1 ? '' : 's'} ({st.upgrade_points} pts)
        </div>
      </div>

      {msg && <p className="sub ok-msg">{msg}</p>}
      {err && <p className="sub err">{err}</p>}

      <div className="two-col" style={{ marginTop: 16 }}>
        <div className="panel-box stack">
          <div className="section-top">
            <h3>Stadium Condition</h3>
            {st.stadium_bonus_active ? (
              <span className="tag ok">Bonus Active (+5%)</span>
            ) : (
              <span className="tag pending">{stProg}/{stReq} Trivia</span>
            )}
          </div>
          <div className="meter">
            <div className="meter-label">
              <span>Stadium Bonus Progress</span>
              <span>
                {stProg} / {stReq} Questions
              </span>
            </div>
            <div className="bar">
              <div style={{ width: `${Math.min(100, (stProg / stReq) * 100)}%` }} />
            </div>
          </div>
          <p className="sub">
            Spend <strong>2 trivia questions</strong> to unlock the weekly <strong>+5% Stadium Score Bonus</strong> for your entire lineup.
          </p>
          <button
            className="cta small"
            disabled={busy || st.stadium_bonus_active || credits < 1}
            onClick={() => spend('STADIUM_BONUS')}
          >
            {st.stadium_bonus_active
              ? 'Stadium Bonus Unlocked (2/2)'
              : 'Spend 1 Trivia Credit → Stadium Bonus'}
          </button>
        </div>

        <div className="panel-box stack">
          <div className="section-top">
            <h3>Player Attrition</h3>
            {st.attrition_shield_active ? (
              <span className="tag ok">Protected (No Loss)</span>
            ) : (
              <span className="tag pending">{atProg}/{atReq} Trivia</span>
            )}
          </div>
          <div className="meter">
            <div className="meter-label">
              <span>Attrition Shield Progress</span>
              <span>
                {atProg} / {atReq} Questions
              </span>
            </div>
            <div className="bar">
              <div style={{ width: `${Math.min(100, (atProg / atReq) * 100)}%` }} />
            </div>
          </div>
          <p className="sub">
            Spend <strong>2 trivia questions</strong> to activate the <strong>Attrition Shield</strong> and fend off losing points (-5% penalty without shield).
          </p>
          <button
            className="cta small"
            disabled={busy || st.attrition_shield_active || credits < 1}
            onClick={() => spend('ATTRITION_SHIELD')}
          >
            {st.attrition_shield_active
              ? 'Attrition Shield Active (2/2)'
              : 'Spend 1 Trivia Credit → Attrition Shield'}
          </button>
        </div>
      </div>

      <p className="sub" style={{ marginTop: 14 }}>
        Answer Daily Trivia correctly to earn 1 trivia credit (25 pts). Progress resets each time a new week starts.
      </p>
    </section>
  )
}

/* ---------- Login Screen (Supabase Auth or Local Dev Fallback) ---------- */
function Login({
  authConfig,
  onLoggedIn,
}: {
  authConfig: AuthConfig | null
  onLoggedIn: (acct: Account) => void
}) {
  const useSupabase = Boolean(authConfig?.supabase_configured)
  const [mode, setMode] = useState<'signin' | 'signup'>('signin')
  const [username, setUsername] = useState(useSupabase ? '' : 'epayne')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState(useSupabase ? '' : 'password')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    setErr(null)
    setNotice(null)
    setBusy(true)
    try {
      const supabase = getSupabaseClient()
      if (useSupabase && supabase) {
        if (mode === 'signup') {
          if (username.trim().length < 2) {
            setErr('Username must be at least 2 characters.')
            return
          }
          if (password.length < 6) {
            setErr('Password must be at least 6 characters.')
            return
          }
          const { data, error } = await supabase.auth.signUp({
            email: email.trim(),
            password,
            options: { data: { username: username.trim() } },
          })
          if (error) {
            setErr(error.message)
            return
          }
          if (!data.session) {
            setNotice('Account created! Check your email to verify your address, then sign in.')
            setMode('signin')
            return
          }
        } else {
          const { error } = await supabase.auth.signInWithPassword({
            email: email.trim(),
            password,
          })
          if (error) {
            setErr(error.message)
            return
          }
        }
        const acct = await getMyAccount()
        onLoggedIn(acct)
        return
      }

      const res = await loginAccount(username.trim(), password)
      setStoredUserId(res.account.id)
      onLoggedIn(res.account)
    } catch (error) {
      const apiErr = error as ApiError
      setErr(apiErr.body?.error || apiErr.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="login">
      <form onSubmit={submit}>
        <div className="brand big">
          ULTIMATE <span>FANTASY</span>
        </div>

        {useSupabase ? (
          <>
            <div className="auth-tabs">
              <button
                type="button"
                className={mode === 'signin' ? 'active' : ''}
                onClick={() => {
                  setMode('signin')
                  setErr(null)
                  setNotice(null)
                }}
              >
                Sign In
              </button>
              <button
                type="button"
                className={mode === 'signup' ? 'active' : ''}
                onClick={() => {
                  setMode('signup')
                  setErr(null)
                  setNotice(null)
                }}
              >
                Create Account
              </button>
            </div>
            {mode === 'signup' && (
              <input
                placeholder="Username"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                required
              />
            )}
            <input
              placeholder="Email address"
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              required
            />
            <input
              placeholder="Password (min 6 chars)"
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
            />
          </>
        ) : (
          <>
            <p className="sub center" style={{ margin: 0 }}>
              Supabase keys not yet configured in backend/.env &mdash; using local dev login.
            </p>
            <input
              placeholder="Username"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              required
            />
            <input
              placeholder="Password"
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </>
        )}

        {notice && <p className="sub ok-msg" style={{ margin: 0 }}>{notice}</p>}
        {err && <p className="sub err" style={{ margin: 0 }}>{err}</p>}
        <button className="cta" type="submit" disabled={busy}>
          {busy
            ? mode === 'signup' && useSupabase
              ? 'Creating Account...'
              : 'Signing In...'
            : mode === 'signup' && useSupabase
              ? 'Create Account'
              : 'Sign In'}
        </button>
      </form>
    </div>
  )
}

/* ---------- One-Time Coach Gate (only if an existing team has no coach yet) ---------- */
function OneTimeCoachGate({
  league,
  onChosen,
}: {
  league: LeagueSummary
  onChosen: () => void
}) {
  const [choice, setChoice] = useState<'running' | 'receiver' | 'qb' | null>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)

  const confirm = async () => {
    if (!choice || !league.team_id) return
    setBusy(true)
    setErr(null)
    try {
      await updateTeam(league.team_id, { coach_trait: choice })
      onChosen()
    } catch (e) {
      const apiErr = e as ApiError
      setErr(apiErr.body?.error || apiErr.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="card wide">
      <CoachHome
        value={choice}
        onChange={setChoice}
        heading={`Choose Your Coach for ${league.team_name || league.name}`}
      />
      {err && <p className="sub err center">{err}</p>}
      <div className="center" style={{ marginTop: 12 }}>
        <button className="cta" disabled={!choice || busy} onClick={confirm}>
          {busy ? 'Confirming...' : 'Lock In Coach'}
        </button>
      </div>
    </section>
  )
}

type LeagueTab = 'My Team' | 'Schedule' | 'Trivia' | 'Stadium' | 'Manage Team'
const LEAGUE_TABS: LeagueTab[] = ['My Team', 'Schedule', 'Trivia', 'Stadium', 'Manage Team']

export default function App() {
  const [authConfig, setAuthConfig] = useState<AuthConfig | null>(null)
  const [account, setAccount] = useState<Account | null>(null)
  const [leagues, setLeagues] = useState<LeagueSummary[]>([])
  const [leaguesLoading, setLeaguesLoading] = useState(false)
  const [leaguesErr, setLeaguesErr] = useState<Error | null>(null)
  const [booting, setBooting] = useState(true)

  // Navigation state:
  // - Default first screen after login is strictly 'leagues'
  // - Selecting a league opens the league workspace (My Team, Schedule, Trivia, Stadium, Manage Team)
  // - Clicking Manage League opens LeagueManager
  // - Clicking My Account (top right) opens AccountPage
  const [view, setView] = useState<'leagues' | 'league' | 'manage' | 'account'>('leagues')
  const [activeLeagueId, setActiveLeagueId] = useState<string | null>(null)
  const [managingLeagueId, setManagingLeagueId] = useState<string | null>(null)
  const [leagueTab, setLeagueTab] = useState<LeagueTab>('My Team')
  const [prevView, setPrevView] = useState<'leagues' | 'league' | 'manage'>('leagues')
  const [advancingSeason, setAdvancingSeason] = useState(false)
  const [seasonBannerMsg, setSeasonBannerMsg] = useState<string | null>(null)

  const refreshLeagues = useCallback(async () => {
    setLeaguesLoading(true)
    try {
      const res = await listLeagues()
      setAccount(res.account)
      setLeagues(res.leagues)
      setLeaguesErr(null)
    } catch (e) {
      setLeaguesErr(e as Error)
    } finally {
      setLeaguesLoading(false)
      setBooting(false)
    }
  }, [])

  useEffect(() => {
    let subscription: { unsubscribe: () => void } | null = null
    let mounted = true

    loadAuthConfig().then(async (cfg) => {
      if (!mounted) return
      setAuthConfig(cfg)
      const supabase = getSupabaseClient()

      if (cfg.supabase_configured && supabase) {
        const { data } = await supabase.auth.getSession()
        if (data.session) {
          await refreshLeagues()
        } else {
          setBooting(false)
        }
        const sub = supabase.auth.onAuthStateChange((event) => {
          if (event === 'SIGNED_OUT') {
            setAccount(null)
            setLeagues([])
            setActiveLeagueId(null)
            setManagingLeagueId(null)
            setView('leagues')
          }
        })
        subscription = sub.data.subscription
      } else if (getStoredUserId()) {
        await refreshLeagues()
      } else {
        setBooting(false)
      }
    })

    return () => {
      mounted = false
      subscription?.unsubscribe()
    }
  }, [refreshLeagues])

  if (booting) {
    return (
      <div className="login">
        <p className="sub">Loading Ultimate Fantasy…</p>
      </div>
    )
  }

  if (!account) {
    return (
      <Login
        authConfig={authConfig}
        onLoggedIn={(acct) => {
          setAccount(acct)
          setView('leagues')
          setActiveLeagueId(null)
          setManagingLeagueId(null)
          refreshLeagues()
        }}
      />
    )
  }

  const activeLeague = leagues.find((l) => l.id === activeLeagueId) || null
  const showHints = Boolean(account.settings?.show_stat_hints ?? true)

  const goToLeagues = () => {
    setView('leagues')
    setActiveLeagueId(null)
    setManagingLeagueId(null)
    refreshLeagues()
  }

  const enterLeague = (l: LeagueSummary) => {
    setActiveLeagueId(l.id)
    setManagingLeagueId(null)
    setLeagueTab('My Team')
    setSeasonBannerMsg(null)
    setView('league')
  }

  const handleQuickAdvanceSeason = async () => {
    if (!activeLeague || advancingSeason) return
    setAdvancingSeason(true)
    setSeasonBannerMsg(null)
    try {
      const res = await advanceLeagueWeek(activeLeague.id)
      setSeasonBannerMsg(res.message)
      await refreshLeagues()
    } catch (e) {
      const apiErr = e as ApiError
      setSeasonBannerMsg(`Advance failed: ${apiErr.body?.error || apiErr.message}`)
    } finally {
      setAdvancingSeason(false)
    }
  }

  const handleQuickSyncWeek = async () => {
    if (!activeLeague || advancingSeason) return
    setAdvancingSeason(true)
    setSeasonBannerMsg(null)
    try {
      const res = await syncLeagueCurrentWeek(activeLeague.id, false)
      setSeasonBannerMsg(res.message)
      await refreshLeagues()
    } catch (e) {
      const apiErr = e as ApiError
      setSeasonBannerMsg(`Sync failed: ${apiErr.body?.error || apiErr.message}`)
    } finally {
      setAdvancingSeason(false)
    }
  }

  const openManageLeague = (leagueId: string) => {
    setManagingLeagueId(leagueId)
    setView('manage')
  }

  const openAccount = () => {
    if (view !== 'account') {
      setPrevView(view)
    }
    setView('account')
  }

  const signOut = async () => {
    const supabase = getSupabaseClient()
    if (supabase) {
      await supabase.auth.signOut().catch(() => {})
    }
    setStoredUserId(null)
    setAccount(null)
    setLeagues([])
    setActiveLeagueId(null)
    setManagingLeagueId(null)
    setView('leagues')
  }

  return (
    <div className="app">
      <header>
        <button
          type="button"
          className="brand-btn"
          onClick={goToLeagues}
          title="Go to Leagues view"
        >
          <span className="brand">
            ULTIMATE <span>FANTASY</span>
          </span>
          {view !== 'leagues' && <span className="brand-sub">&larr; Leagues</span>}
        </button>

        <nav>
          {view === 'league' &&
            activeLeague &&
            !activeLeague.needs_coach_selection &&
            LEAGUE_TABS.map((tab) => (
              <button
                key={tab}
                className={tab === leagueTab ? 'active' : ''}
                onClick={() => setLeagueTab(tab)}
              >
                {tab}
              </button>
            ))}
        </nav>

        <div className="header-right">
          {view === 'league' && activeLeague && (
            <span className="league-pill" title={activeLeague.name}>
              {activeLeague.name} &middot; W{activeLeague.current_week}
            </span>
          )}
          <button
            className={'logout' + (view === 'account' ? ' active-btn' : '')}
            onClick={openAccount}
          >
            My Account ({account.username})
          </button>
          <button className="logout" onClick={signOut}>
            Sign Out
          </button>
        </div>
      </header>

      <main>
        {view === 'leagues' && (
          <Leagues
            account={account}
            leagues={leagues}
            loading={leaguesLoading}
            error={leaguesErr}
            onRefresh={refreshLeagues}
            onEnterLeague={enterLeague}
            onManageLeague={openManageLeague}
          />
        )}

        {view === 'manage' && managingLeagueId && (
          <LeagueManager
            leagueId={managingLeagueId}
            onBack={goToLeagues}
            onChanged={refreshLeagues}
          />
        )}

        {view === 'account' && (
          <AccountPage
            account={account}
            onUpdated={(updated) => setAccount(updated)}
            onBack={() => setView(prevView)}
            onSignOut={signOut}
          />
        )}

        {view === 'league' && activeLeague && (
          activeLeague.needs_coach_selection ? (
            <OneTimeCoachGate league={activeLeague} onChosen={refreshLeagues} />
          ) : (
            <>
              {activeLeague.is_admin && (
                <div className="season-control-bar">
                  <div>
                    <strong>Season {activeLeague.season}</strong> &middot;{' '}
                    {activeLeague.is_active ? `Week ${activeLeague.current_week}` : 'Season Complete'}
                  </div>
                  <div className="inline" style={{ flexWrap: 'wrap' }}>
                    {activeLeague.is_active && (
                      <>
                        <button
                          className="logout"
                          type="button"
                          onClick={handleQuickSyncWeek}
                          disabled={advancingSeason}
                        >
                          Pull &amp; Score Week {activeLeague.current_week}
                        </button>
                        <button
                          className="cta small"
                          type="button"
                          onClick={handleQuickAdvanceSeason}
                          disabled={advancingSeason}
                        >
                          {advancingSeason
                            ? 'Advancing...'
                            : `Advance Season → Week ${activeLeague.current_week + 1}`}
                        </button>
                      </>
                    )}
                    <button
                      className="logout"
                      type="button"
                      onClick={() => openManageLeague(activeLeague.id)}
                    >
                      Manage League
                    </button>
                  </div>
                </div>
              )}
              {seasonBannerMsg && (
                <div className="season-toast">
                  <span>{seasonBannerMsg}</span>
                  <button className="logout" onClick={() => setSeasonBannerMsg(null)}>Dismiss</button>
                </div>
              )}
              {leagueTab === 'My Team' && <MyTeam league={activeLeague} showHints={showHints} />}
              {leagueTab === 'Schedule' && <Schedule league={activeLeague} showHints={showHints} />}
              {leagueTab === 'Trivia' && <Trivia />}
              {leagueTab === 'Stadium' && <Stadium league={activeLeague} />}
              {leagueTab === 'Manage Team' && activeLeague.team_id && (
                <ManageTeam teamId={activeLeague.team_id} onTeamUpdated={refreshLeagues} />
              )}
            </>
          )
        )}
      </main>
    </div>
  )
}
