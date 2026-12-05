// Thin wrapper around the Flask API (see backend/app/routes). Requests go through the Vite proxy.
import { getAccessToken } from './supabase'
import type {
  Account,
  AccountSettings,
  ApiError,
  AvailablePlayer,
  CurrentMatchup,
  LeagueDetail,
  LeagueScheduleResponse,
  LeagueSummary,
  MonthlyUsage,
  Position,
  Stadium,
  TeamInfo,
  TeamRosterResponse,
  TriviaQuestion,
  TriviaResult,
  UpgradeType,
  WeekSyncSummary,
} from '../types'

const USER_ID_KEY = 'uf.userId'

export function getStoredUserId(): string | null {
  try {
    return localStorage.getItem(USER_ID_KEY)
  } catch {
    return null
  }
}

export function setStoredUserId(id: string | null) {
  try {
    if (id) localStorage.setItem(USER_ID_KEY, id)
    else localStorage.removeItem(USER_ID_KEY)
  } catch {
    // ignore storage errors
  }
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...(options.headers as Record<string, string> | undefined),
  }
  const token = await getAccessToken()
  if (token) {
    headers['Authorization'] = `Bearer ${token}`
  } else {
    const uid = getStoredUserId()
    if (uid) {
      headers['X-Test-User-Id'] = uid
    }
  }

  const res = await fetch('/api/v1' + path, {
    ...options,
    headers,
  })
  const body = await res.json().catch(() => ({}))
  if (!res.ok) {
    throw Object.assign(new Error(body.error || body.message || res.statusText), {
      status: res.status,
      body,
    }) as ApiError
  }
  return body
}

// ---- Account ----
export const loginAccount = (username: string, password: string) =>
  request<{ account: Account; created: boolean }>('/account/login', {
    method: 'POST',
    body: JSON.stringify({ username, password }),
  })

export const getMyAccount = () => request<Account>('/account/me')

export const updateMyAccount = (payload: {
  username?: string
  current_password?: string
  new_password?: string
  settings?: AccountSettings
}) =>
  request<{ message: string; account: Account }>('/account/me', {
    method: 'PATCH',
    body: JSON.stringify(payload),
  })

// ---- Leagues & Invites ----
export const listLeagues = () => request<{ account: Account; leagues: LeagueSummary[] }>('/leagues')

export const createLeague = (payload: { name: string; team_name: string; coach_trait: string }) =>
  request<{ league: LeagueSummary; team: TeamInfo }>('/leagues', {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const getLeagueDetail = (leagueId: string) => request<LeagueDetail>(`/leagues/${leagueId}`)

export const updateLeague = (
  leagueId: string,
  payload: { name?: string; season?: number; multipliers?: Partial<Record<Position, number>> },
) =>
  request<{ message: string; league: LeagueDetail }>(`/leagues/${leagueId}`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  })

export const deleteLeague = (leagueId: string) =>
  request<{ message: string }>(`/leagues/${leagueId}`, { method: 'DELETE' })

export const invitePlayer = (leagueId: string, identifier: string) =>
  request<{ message: string }>(`/leagues/${leagueId}/invites`, {
    method: 'POST',
    body: JSON.stringify({ identifier }),
  })

export const removeMember = (leagueId: string, memberId: number) =>
  request<{ message: string }>(`/leagues/${leagueId}/members/${memberId}`, { method: 'DELETE' })

export const acceptInvite = (leagueId: string, team_name: string, coach_trait: string) =>
  request<{ message: string; team: TeamInfo }>(`/leagues/${leagueId}/accept`, {
    method: 'POST',
    body: JSON.stringify({ team_name, coach_trait }),
  })

export const declineInvite = (leagueId: string) =>
  request<{ message: string }>(`/leagues/${leagueId}/decline`, { method: 'POST' })

// ---- Rosters & Player Search ----
export const getTeamRoster = (leagueId: string, teamId: string) =>
  request<TeamRosterResponse>(`/leagues/${leagueId}/teams/${teamId}/roster`)

export const setTeamRosterSlot = (leagueId: string, teamId: string, slot_code: string, player_id: string | null) =>
  request<{ message: string }>(`/leagues/${leagueId}/teams/${teamId}/roster`, {
    method: 'PUT',
    body: JSON.stringify({ slot_code, player_id }),
  })

export const searchAvailablePlayers = (leagueId: string, slot: string, search: string) => {
  const qs = new URLSearchParams()
  if (slot) qs.set('slot', slot)
  if (search) qs.set('search', search)
  return request<{ players: AvailablePlayer[] }>(`/leagues/${leagueId}/available-players?${qs.toString()}`)
}

export const autofillRosters = (leagueId: string, team_id?: string, overwrite = false) =>
  request<{ message: string; slots_filled: number; teams_updated: number }>(
    `/leagues/${leagueId}/autofill-rosters`,
    {
      method: 'POST',
      body: JSON.stringify({ team_id: team_id || null, overwrite }),
    },
  )

// ---- Schedule & Admin Week Advance ----
export const randomizeSchedule = (leagueId: string, weeks = 14) =>
  request<{ message: string; created_count: number }>(`/leagues/${leagueId}/schedule/randomize`, {
    method: 'POST',
    body: JSON.stringify({ weeks }),
  })

export const getLeagueSchedule = (leagueId: string) =>
  request<LeagueScheduleResponse>(`/leagues/${leagueId}/schedule`)

export const advanceLeagueWeek = (leagueId: string) =>
  request<{
    message: string
    previous_week: number
    current_week: number
    season: number
    is_active: boolean
    finished_week_sync?: WeekSyncSummary | null
    next_week_sync?: WeekSyncSummary | null
    monthly_usage?: MonthlyUsage
  }>(`/leagues/${leagueId}/advance-week`, { method: 'POST' })

export const syncLeagueCurrentWeek = (leagueId: string, force = false) =>
  request<{
    message: string
    week: number
    season: number
    sync: WeekSyncSummary
    monthly_usage?: MonthlyUsage
  }>(`/leagues/${leagueId}/sync-week`, {
    method: 'POST',
    body: JSON.stringify({ force }),
  })

export const syncNflPlayers = (force = false) =>
  request<{
    message: string
    synced: number
    api_calls_made: number
    monthly_usage?: MonthlyUsage
  }>(`/nfl/sync/players${force ? '?force=true' : ''}`, { method: 'POST' })

// ---- Teams & Stadium ----
export const getTeam = (teamId: string) => request<TeamInfo>(`/teams/${teamId}`)

export const updateTeam = (
  teamId: string,
  payload: { name?: string; stadium_name?: string; coach_trait?: string },
) =>
  request<{ message: string; team: TeamInfo; stadium: Stadium | null }>(`/teams/${teamId}`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  })

export const getStadium = (teamId: string) => request<Stadium>(`/teams/${teamId}/stadium`)

export const upgradeStadium = (teamId: string, upgrade_type: UpgradeType, points_to_spend = 25) =>
  request<{ message: string; remaining_points: number; trivia_credits: number; stadium: Stadium }>(
    `/teams/${teamId}/stadium/upgrade`,
    {
      method: 'POST',
      body: JSON.stringify({ upgrade_type, points_to_spend }),
    },
  )

// ---- Matchups ----
export const getCurrentMatchup = (leagueId?: string, week?: number) => {
  const qs = new URLSearchParams()
  if (leagueId) qs.set('league_id', leagueId)
  if (week != null) qs.set('week', String(week))
  const suffix = qs.toString() ? `?${qs.toString()}` : ''
  return request<CurrentMatchup>(`/matchups/current${suffix}`)
}

export const getMatchupById = (matchupId: string) => request<CurrentMatchup>(`/matchups/${matchupId}`)

// ---- Trivia ----
export const getTriviaQuestion = () => request<TriviaQuestion>('/trivia/question')

export const submitTrivia = (question_id: number, selected_option_index: number) =>
  request<TriviaResult>('/trivia/submit', {
    method: 'POST',
    body: JSON.stringify({ question_id, selected_option_index }),
  })
