// Shared TypeScript shapes matching the Flask API (backend/app/routes, models.py).

export type Position = 'QB' | 'RB' | 'WR' | 'TE' | 'K' | 'DEF'

export interface CoachTrait {
  id: 'running' | 'receiver' | 'qb'
  style_id?: number
  name: string
  blurb: string
  multiplier: number
  positions: Position[]
}

export interface AccountSettings {
  notifications?: boolean
  show_stat_hints?: boolean
  [key: string]: unknown
}

export interface Account {
  id: string
  player_id: string
  username: string
  email?: string | null
  settings: AccountSettings
  created_at?: string | null
}

export interface AuthConfig {
  supabase_configured: boolean
  supabase_url: string | null
  supabase_anon_key: string | null
  allow_auth_bypass: boolean
}

export interface LeagueSummary {
  id: string
  name: string
  admin_user_id: string
  current_week: number
  season: number
  is_active: boolean
  multipliers: Record<Position, number>
  is_admin: boolean
  membership_status: 'ACCEPTED' | 'PENDING'
  team_id: string | null
  team_name: string | null
  coach: CoachTrait | null
  needs_coach_selection: boolean
  accepted_count: number
  pending_count: number
  created_at?: string | null
}

export interface LeagueMember {
  id: number
  league_id: string
  user_id: string | null
  player_id: string
  username: string | null
  status: 'PENDING' | 'ACCEPTED'
  team_id: string | null
  team_name: string | null
  coach: CoachTrait | null
  created_at?: string | null
  accepted_at?: string | null
}

export interface RosterSlotMeta {
  code: string
  label: string
  eligible: string[]
}

export interface ActiveNflGame {
  game_id: string
  season: number
  week: number
  home_team: string | null
  away_team: string | null
  game_status: string | null
  game_date: string | null
  updated_at?: string | null
}

export interface MonthlyUsage {
  month_key: string
  requests_used: number
  monthly_limit: number
  remaining: number
  updated_at?: string | null
}

export interface WeekSyncSummary {
  synced_from_tank01?: boolean
  season?: number
  week?: number
  games_processed?: number
  active_games_count?: number
  players_synced?: number
  api_calls_made?: number
  skipped_already_synced?: boolean
  warning?: string
}

export interface LeagueDetail {
  id: string
  name: string
  admin_user_id: string
  current_week: number
  season: number
  is_active: boolean
  multipliers: Record<Position, number>
  is_admin: boolean
  members: LeagueMember[]
  matchup_count: number
  roster_slots: RosterSlotMeta[]
  active_nfl_games?: ActiveNflGame[]
  synced_weeks?: number[]
  monthly_usage?: MonthlyUsage
}

export interface PlayerInfo {
  id: string
  name: string
  position: string
  nfl_team: string | null
  college: string | null
}

export interface RosterSlotEntry extends RosterSlotMeta {
  player_id: string | null
  player: PlayerInfo | null
}

export interface TakenPlayerInfo {
  team_id: string
  team_name: string
  slot_code: string
}

export interface AvailablePlayer extends PlayerInfo {
  is_rostered: boolean
  rostered_by: TakenPlayerInfo | null
}

export interface TeamInfo {
  id: string
  league_id: string | null
  user_id: string | null
  name: string
  coach_style_id: number
  coach_trait: string | null
  coach: CoachTrait | null
  upgrade_points: number
  stadium?: Stadium | null
}

export interface TeamRosterResponse {
  league_id: string
  team: TeamInfo
  slots: RosterSlotEntry[]
  taken_players: Record<string, TakenPlayerInfo>
}

export interface StatLine {
  label: string
  value: number
  unit?: string
  rate: number
  points: number
}

export interface ScoreBreakdown {
  source: string
  stats: StatLine[]
  base_score: number
  league_multiplier: number
  coach_name: string | null
  coach_multiplier: number
  coach_applied: boolean
  stadium_bonus_active: boolean
  stadium_multiplier: number
  attrition_shield_active: boolean
  attrition_multiplier: number
  total_multiplier: number
  final_score: number
}

export interface RosterEntry {
  id: number | string
  player_id: string
  player_name: string | null
  position: string | null
  nfl_team?: string | null
  college: string | null
  slot_code?: string | null
  starter: boolean
  base_score: number
  multiplier: number
  final_score: number
  score_breakdown?: ScoreBreakdown | null
}

export interface MatchupTeam {
  id: string
  name: string
  coach?: CoachTrait | null
  stadium_bonus_active?: boolean
  attrition_shield_active?: boolean
  score: number
  roster: RosterEntry[]
}

export interface CurrentMatchup {
  matchup_id: string
  league_id?: string | null
  week: number
  season: number
  status: string
  my_team_id?: string | null
  home_team: MatchupTeam
  away_team: MatchupTeam
}

export interface ScheduleItem {
  matchup_id: string
  week: number
  status: string
  is_past: boolean
  is_current: boolean
  is_home: boolean
  opponent_id: string | null
  opponent_name: string
  my_score: number
  opponent_score: number
  outcome: 'W' | 'L' | 'T' | null
}

export interface LeagueScheduleResponse {
  league_id: string
  current_week: number
  season: number
  team_id: string | null
  schedule: ScheduleItem[]
}

export interface Stadium {
  team_id: string
  team_name?: string
  upgrade_points: number
  trivia_credits?: number
  points_per_credit?: number
  stadium_name: string
  stadium_quality: number
  player_attrition: number
  stadium_trivia_progress: number
  stadium_trivia_required: number
  stadium_bonus_active: boolean
  attrition_trivia_progress: number
  attrition_trivia_required: number
  attrition_shield_active: boolean
}

export type UpgradeType = 'STADIUM_BONUS' | 'ATTRITION_SHIELD' | 'TURF' | 'MEDICAL' | 'FACILITIES'

export interface TriviaQuestion {
  id: number
  question: string
  options: string[]
  points_reward: number
  attempted: boolean
  is_correct?: boolean
  selected_option_index?: number | null
  correct_option_index?: number
  status_message?: string
}

export interface TriviaResult {
  is_correct: boolean
  points_awarded: number
  selected_option_index?: number
  correct_option_index: number
  attempted?: boolean
  status_message?: string
}

export interface ApiError extends Error {
  status: number
  body: {
    error?: string
    message?: string
    status_message?: string
    is_correct?: boolean
    correct_option_index?: number
    selected_option_index?: number
  }
}
