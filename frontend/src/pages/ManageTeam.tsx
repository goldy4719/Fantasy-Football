import { useEffect, useState } from 'react'
import { getTeam, updateTeam } from '../api/client'
import type { ApiError, TeamInfo } from '../types'
import CoachHome from './CoachHome'

interface Props {
  teamId: string
  onTeamUpdated: () => void
}

export default function ManageTeam({ teamId, onTeamUpdated }: Props) {
  const [team, setTeam] = useState<TeamInfo | null>(null)
  const [name, setName] = useState('')
  const [stadiumName, setStadiumName] = useState('')
  const [coachChoice, setCoachChoice] = useState<'running' | 'receiver' | 'qb' | null>(null)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [msg, setMsg] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)

  const load = () => {
    setLoading(true)
    getTeam(teamId)
      .then((t) => {
        setTeam(t)
        setName(t.name)
        setStadiumName(t.stadium?.stadium_name || '')
        setErr(null)
      })
      .catch((e: ApiError) => setErr(e.body?.error || e.message))
      .finally(() => setLoading(false))
  }

  useEffect(() => {
    load()
  }, [teamId])

  const save = async (e: React.FormEvent) => {
    e.preventDefault()
    setErr(null)
    setMsg(null)
    setSaving(true)
    try {
      await updateTeam(teamId, {
        name: name.trim(),
        stadium_name: stadiumName.trim() || undefined,
        coach_trait: !team?.coach && coachChoice ? coachChoice : undefined,
      })
      setMsg('Team updated!')
      onTeamUpdated()
      load()
    } catch (e) {
      const apiErr = e as ApiError
      setErr(apiErr.body?.error || apiErr.message)
    } finally {
      setSaving(false)
    }
  }

  if (loading && !team) {
    return (
      <section className="card">
        <h2>Manage Team</h2>
        <p className="sub">Loading team…</p>
      </section>
    )
  }

  return (
    <section className="card wide">
      <h2>Manage Team</h2>
      {msg && <p className="sub ok-msg">{msg}</p>}
      {err && <p className="sub err">{err}</p>}

      <form className="stack" onSubmit={save}>
        <label className="field">
          Team Name
          <input value={name} onChange={(e) => setName(e.target.value)} required />
        </label>

        <label className="field">
          Stadium Name
          <input value={stadiumName} onChange={(e) => setStadiumName(e.target.value)} />
        </label>

        {team?.coach ? (
          <div className="panel-box">
            <h3>Coaching Style (Locked)</h3>
            <div className="row">
              <span className="mult small-mult">{team.coach.multiplier}x</span>
              <div className="grow">
                <strong>{team.coach.name}</strong>
                <div className="sub">{team.coach.blurb}</div>
              </div>
              <span className="tag">{team.coach.positions.join(' / ')}</span>
            </div>
            <p className="sub">Coaching style is chosen once when joining a league and cannot be changed.</p>
          </div>
        ) : (
          <CoachHome
            value={coachChoice}
            onChange={setCoachChoice}
            heading="Choose Your Coach (One-Time Choice)"
          />
        )}

        <div>
          <button className="cta small" type="submit" disabled={saving}>
            {saving ? 'Saving...' : 'Save Team Changes'}
          </button>
        </div>
      </form>
    </section>
  )
}
