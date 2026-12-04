import { useState } from 'react'
import { updateMyAccount } from '../api/client'
import { getSupabaseClient } from '../api/supabase'
import type { Account, ApiError } from '../types'

interface Props {
  account: Account
  onUpdated: (acct: Account) => void
  onBack: () => void
  onSignOut: () => void
}

export default function AccountPage({ account, onUpdated, onBack, onSignOut }: Props) {
  const [username, setUsername] = useState(account.username)
  const [currentPassword, setCurrentPassword] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [notifications, setNotifications] = useState(Boolean(account.settings?.notifications ?? true))
  const [showStatHints, setShowStatHints] = useState(Boolean(account.settings?.show_stat_hints ?? true))
  const [copied, setCopied] = useState(false)
  const [saving, setSaving] = useState(false)
  const [msg, setMsg] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)

  const copyPlayerId = () => {
    navigator.clipboard?.writeText(account.player_id).catch(() => {})
    setCopied(true)
    setTimeout(() => setCopied(false), 1800)
  }

  const saveProfile = async (e: React.FormEvent) => {
    e.preventDefault()
    setErr(null)
    setMsg(null)
    setSaving(true)
    try {
      const res = await updateMyAccount({
        username: username.trim(),
        settings: { notifications, show_stat_hints: showStatHints },
      })
      onUpdated(res.account)
      setMsg('Profile & settings saved.')
    } catch (error) {
      const apiErr = error as ApiError
      setErr(apiErr.body?.error || apiErr.message)
    } finally {
      setSaving(false)
    }
  }

  const savePassword = async (e: React.FormEvent) => {
    e.preventDefault()
    setErr(null)
    setMsg(null)
    if (!newPassword || newPassword.length < 6) {
      setErr('New password must be at least 6 characters.')
      return
    }
    if (newPassword !== confirmPassword) {
      setErr('New passwords do not match.')
      return
    }
    setSaving(true)
    try {
      const supabase = getSupabaseClient()
      if (supabase) {
        const { error } = await supabase.auth.updateUser({ password: newPassword })
        if (error) {
          setErr(error.message)
          return
        }
      } else {
        const res = await updateMyAccount({
          current_password: currentPassword,
          new_password: newPassword,
        })
        onUpdated(res.account)
      }
      setCurrentPassword('')
      setNewPassword('')
      setConfirmPassword('')
      setMsg('Password updated successfully.')
    } catch (error) {
      const apiErr = error as ApiError
      setErr(apiErr.body?.error || apiErr.message)
    } finally {
      setSaving(false)
    }
  }

  const usingSupabase = Boolean(getSupabaseClient())

  return (
    <section className="card wide">
      <div className="section-top">
        <button className="logout" onClick={onBack}>&larr; Back</button>
        <button className="logout danger" onClick={onSignOut}>Sign Out</button>
      </div>
      <h2 className="mgr-title">My Account</h2>

      <div className="id-box">
        <div>
          <span className="sub">Your Player ID (share with a League Manager to get invited)</span>
          <div className="pid big-pid">{account.player_id}</div>
          {account.email && <div className="sub">Email: {account.email}</div>}
        </div>
        <button className="cta small" type="button" onClick={copyPlayerId}>
          {copied ? 'Copied!' : 'Copy ID'}
        </button>
      </div>

      {msg && <p className="sub ok-msg">{msg}</p>}
      {err && <p className="sub err">{err}</p>}

      <form onSubmit={saveProfile} className="stack">
        <h3>Profile &amp; Settings</h3>
        <label className="field">
          Username
          <input value={username} onChange={(e) => setUsername(e.target.value)} required />
        </label>

        <label className="toggle-row">
          <input
            type="checkbox"
            checked={notifications}
            onChange={(e) => setNotifications(e.target.checked)}
          />
          <span>Matchup &amp; invite notifications</span>
        </label>

        <label className="toggle-row">
          <input
            type="checkbox"
            checked={showStatHints}
            onChange={(e) => setShowStatHints(e.target.checked)}
          />
          <span>Show clickable point breakdown hints on matchup scores</span>
        </label>

        <div>
          <button className="cta small" type="submit" disabled={saving}>
            Save Profile &amp; Settings
          </button>
        </div>
      </form>

      <form onSubmit={savePassword} className="stack">
        <h3>Change Password</h3>
        {!usingSupabase && (
          <label className="field">
            Current Password
            <input
              type="password"
              value={currentPassword}
              onChange={(e) => setCurrentPassword(e.target.value)}
              placeholder="Enter current password"
            />
          </label>
        )}
        <label className="field">
          New Password
          <input
            type="password"
            value={newPassword}
            onChange={(e) => setNewPassword(e.target.value)}
            placeholder="At least 6 characters"
          />
        </label>
        <label className="field">
          Confirm New Password
          <input
            type="password"
            value={confirmPassword}
            onChange={(e) => setConfirmPassword(e.target.value)}
            placeholder="Repeat new password"
          />
        </label>
        <div>
          <button className="cta small" type="submit" disabled={saving}>
            Update Password
          </button>
        </div>
      </form>
    </section>
  )
}
