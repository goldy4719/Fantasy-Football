// Shared league constants (positions & default multipliers).
import type { Position } from '../types'

export const POSITIONS: Position[] = ['QB', 'RB', 'WR', 'TE', 'K', 'DEF']
export const defaultMultipliers = (): Record<Position, number> => ({
  QB: 1,
  RB: 1,
  WR: 1,
  TE: 1,
  K: 1,
  DEF: 1,
})
