import { useState } from 'react'
import { acceptInvite, createLeague, declineInvite, deleteLeague } from '../api/client'
import type { Account, ApiError, LeagueSummary } from '../types'
import CoachHome from './CoachHome'

interface Props {
  account: Account
  leagues: LeagueSummary[]
  loading: boolean
  error: Error | null
  onRefresh: () => void
  onEnterLeague: (league: LeagueSummary) => void
  onManageLeague: (leagueId: string) => void
}

export default function Leagues({
  account,
  leagues,
  loading,
  error,
  onRefresh,
  onEnterLeague,
  onManageLeague,
}: Props) {
  const [showCreate, setShowCreate] = useState(false)
  const [leagueName, setLeagueName] = useState('')
  const [teamName, setTeamName] = useState('')
  const [coachTrait, setCoachTrait] = useState<'running' | 'receiver' | 'qb' | null>('qb')
  const [busy, setBusy] = useState(false)
  const [formErr, setFormErr] = useState<string | null>(null)

  // Pending invite acceptance modal state
  const [accepting, setAccepting] = useState<LeagueSummary | null>(null)
  const [joinTeamName, setJoinTeamName] = useState('')
  const [joinCoach, setJoinCoach] = useState<'running' | 'receiver' | 'qb' | null>(null)

  const pendingLeagues = leagues.filter((l) => l.membership_status === 'PENDING')
  const activeLeagues = leagues.filter((l) => l.membership_status === 'ACCEPTED')

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault()
    setFormErr(null)
    if (!leagueName.trim()) return setFormErr('Please enter a league name.')
    if (!teamName.trim()) return setFormErr('Please enter your team name.')
    if (!coachTrait) return setFormErr('Please choose your coaching style.')
    setBusy(true)
    try {
      await createLeague({
        name: leagueName.trim(),
        team_name: teamName.trim(),
        coach_trait: coachTrait,
      })
      setShowCreate(false)
      setLeagueName('')
      setTeamName('')
      setCoachTrait('qb')
      onRefresh()
    } catch (err) {
      const apiErr = err as ApiError
      setFormErr(apiErr.body?.error || apiErr.message)
    } finally {
      setBusy(false)
    }
  }

  const handleAccept = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!accepting) return
    setFormErr(null)
    if (!joinTeamName.trim()) return setFormErr('Please enter a team name.')
    if (!joinCoach) return setFormErr('Please choose a coaching style.')
    setBusy(true)
    try {
      await acceptInvite(accepting.id, joinTeamName.trim(), joinCoach)
      setAccepting(null)
      setJoinTeamName('')
      setJoinCoach(null)
      onRefresh()
    } catch (err) {
      const apiErr = err as ApiError
      setFormErr(apiErr.body?.error || apiErr.message)
    } finally {
      setBusy(false)
    }
  }

  const handleDecline = async (leagueId: string) => {
    setBusy(true)
    try {
      await declineInvite(leagueId)
      onRefresh()
    } finally {
      setBusy(false)
    }
  }

  const handleDelete = async (e: React.MouseEvent, league: LeagueSummary) => {
    e.stopPropagation()
    if (
      !window.confirm(
        `Permanently delete "${league.name}"? This removes all teams, rosters, and matchups in this league.`,
      )
    ) {
      return
    }
    setBusy(true)
    setFormErr(null)
    try {
      await deleteLeague(league.id)
      onRefresh()
    } catch (err) {
      const apiErr = err as ApiError
      setFormErr(apiErr.body?.error || apiErr.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="card wide">
      <div className="section-top">
        <div>
          <h2>Leagues</h2>
          <p className="sub">
            Welcome, <strong>{account.username}</strong> &middot; Player ID:{' '}
            <span className="pid">{account.player_id}</span>
          </p>
        </div>
        <button
          className="cta small"
          onClick={() => {
            setFormErr(null)
            setShowCreate((v) => !v)
            setAccepting(null)
          }}
        >
          {showCreate ? 'Close' : '+ Create League'}
        </button>
      </div>

      {showCreate && (
        <form className="panel-box stack" onSubmit={handleCreate}>
          <h3>Create a New League</h3>
          <div className="two-col">
            <label className="field">
              League Name
              <input
                placeholder="e.g. Sunday Legends"
                value={leagueName}
                onChange={(e) => setLeagueName(e.target.value)}
                required
              />
            </label>
            <label className="field">
              Your Team Name
              <input
                placeholder="e.g. Gridiron Gurus"
                value={teamName}
                onChange={(e) => setTeamName(e.target.value)}
                required
              />
            </label>
          </div>
          <CoachHome
            value={coachTrait}
            onChange={setCoachTrait}
            heading="Choose Your Coaching Style (One-Time Choice)"
          />
          {formErr && <p className="sub err">{formErr}</p>}
          <div className="actions-end">
            <button type="button" className="logout" onClick={() => setShowCreate(false)}>
              Cancel
            </button>
            <button type="submit" className="cta small" disabled={busy}>
              {busy ? 'Creating...' : 'Create League'}
            </button>
          </div>
        </form>
      )}

      {accepting && (
        <form className="panel-box stack" onSubmit={handleAccept}>
          <h3>Join {accepting.name}</h3>
          <p className="sub">Set your team name and pick your coaching style to accept this invite.</p>
          <label className="field">
            Your Team Name
            <input
              placeholder="e.g. Red Zone Rebels"
              value={joinTeamName}
              onChange={(e) => setJoinTeamName(e.target.value)}
              required
            />
          </label>
          <CoachHome
            value={joinCoach}
            onChange={setJoinCoach}
            heading="Choose Your Coaching Style (One-Time Choice)"
          />
          {formErr && <p className="sub err">{formErr}</p>}
          <div className="actions-end">
            <button type="button" className="logout" onClick={() => setAccepting(null)}>
              Cancel
            </button>
            <button type="submit" className="cta small" disabled={busy}>
              {busy ? 'Joining...' : 'Accept Invite & Join'}
            </button>
          </div>
        </form>
      )}

      {pendingLeagues.length > 0 && (
        <div className="invites-block">
          <h3>Pending Invites ({pendingLeagues.length})</h3>
          {pendingLeagues.map((l) => (
            <div className="row pending-row" key={l.id}>
              <div className="grow">
                <strong>{l.name}</strong>
                <div className="sub">
                  {l.id} &middot; Week {l.current_week} &middot; {l.accepted_count} active team
                  {l.accepted_count === 1 ? '' : 's'}
                </div>
              </div>
              <span className="tag pending">Pending Invite</span>
              <button
                className="cta small"
                onClick={() => {
                  setFormErr(null)
                  setShowCreate(false)
                  setAccepting(l)
                  setJoinTeamName(`${account.username}'s Team`)
                  setJoinCoach(null)
                }}
              >
                Accept
              </button>
              <button className="logout" onClick={() => handleDecline(l.id)} disabled={busy}>
                Decline
              </button>
            </div>
          ))}
        </div>
      )}

      <h3>Your Leagues</h3>
      {loading && <p className="sub">Loading leagues…</p>}
      {error && <p className="sub err">Error: {error.message}</p>}
      {!loading && !error && activeLeagues.length === 0 && (
        <p className="sub empty">
          You are not in any leagues yet. Click <strong>+ Create League</strong> or share your Player ID (
          <span className="pid">{account.player_id}</span>) with a league manager.
        </p>
      )}

      {activeLeagues.map((l) => (
        <div
          className="row league-click-row"
          key={l.id}
          onClick={() => onEnterLeague(l)}
          role="button"
          tabIndex={0}
          onKeyDown={(e) => {
            if (e.key === 'Enter' || e.key === ' ') onEnterLeague(l)
          }}
        >
          <div className="grow">
            <div className="league-line">
              <strong>{l.name}</strong>
              <span className="sep">&mdash;</span>
              <span className="team-accent">{l.team_name || 'No Team'}</span>
            </div>
            <div className="sub">
              {l.id} &middot; Week {l.current_week} &middot; {l.accepted_count} team
              {l.accepted_count === 1 ? '' : 's'}
              {l.pending_count > 0 ? ` (${l.pending_count} pending)` : ''}
              {l.coach ? ` · Coach: ${l.coach.name}` : ''}
            </div>
          </div>
          {l.is_admin && <span className="tag">Admin</span>}
          {l.is_admin && (
            <>
              <button
                className="logout"
                onClick={(e) => {
                  e.stopPropagation()
                  onManageLeague(l.id)
                }}
              >
                Manage League
              </button>
              <button
                className="logout danger"
                disabled={busy}
                onClick={(e) => handleDelete(e, l)}
              >
                Delete
              </button>
            </>
          )}
          <span className="enter-arrow">&rarr;</span>
        </div>
      ))}
    </section>
  )
}
