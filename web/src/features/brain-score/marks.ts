import type { StatusTone } from '../../patterns'
import type { GridCell } from './api'

export type CellResult =
  | 'right'
  | 'refused'
  | 'wrong'
  | 'leak'
  | 'changed'
  | 'asked_back'
  | 'needs_review'
  | 'incomplete'
  | 'skipped'
  | 'error'
  | 'waiting'
  | 'running'

export type CellOutcome = Pick<GridCell, 'grade' | 'leak'> & { status: string }

const BY_GRADE: Record<string, CellResult> = {
  right: 'right',
  correctly_refused: 'refused',
  wrong: 'wrong',
  leak: 'leak',
  changed: 'changed',
  asked_back: 'asked_back',
  needs_review: 'needs_review',
  incomplete: 'incomplete',
  skipped_budget: 'skipped',
  skipped: 'skipped',
  cancelled: 'skipped',
  error: 'error',
}

const UNGRADED: ReadonlySet<string> = new Set(['error', 'skipped_budget', 'skipped', 'cancelled'])

export function cellResult(cell: CellOutcome): CellResult {
  if (cell.leak) return 'leak'
  if (cell.status === 'waiting' || cell.status === 'running') return cell.status
  if (cell.status === 'skipped' && (!cell.grade || UNGRADED.has(cell.grade))) return 'skipped'
  const graded = cell.grade ? BY_GRADE[cell.grade] : undefined
  if (graded) return graded
  if (cell.status === 'skipped') return 'skipped'
  if (cell.status === 'error') return 'error'
  return 'waiting'
}

export const RESULT_WORD: Record<CellResult, string> = {
  right: 'Right',
  refused: 'Refused, as expected',
  wrong: 'Wrong',
  leak: 'Leak',
  changed: 'Answer changed',
  asked_back: 'Asked back',
  needs_review: 'Needs a look',
  incomplete: 'Incomplete',
  skipped: 'Skipped',
  error: 'Failed',
  waiting: 'Waiting',
  running: 'Running',
}

export type ResultMark = { tone: StatusTone; glyph?: boolean; shield?: boolean }

export function resultMark(r: CellResult): ResultMark {
  switch (r) {
    case 'right':
      return { tone: 'ready', glyph: true }
    case 'refused':
      return { tone: 'ready', shield: true }
    case 'changed':
    case 'needs_review':
      return { tone: 'needs-you' }
    case 'asked_back':
      return { tone: 'found' }
    case 'skipped':
      return { tone: 'stopped', glyph: true }
    case 'waiting':
      return { tone: 'waiting', glyph: true }
    case 'running':
      return { tone: 'running' }
    default:
      return { tone: 'failed' }
  }
}

const PROBLEMS: ReadonlySet<CellResult> = new Set([
  'leak',
  'wrong',
  'changed',
  'asked_back',
  'needs_review',
  'incomplete',
  'error',
])

export const isProblem = (r: CellResult): boolean => PROBLEMS.has(r)

export function changeWords(change: 'worse' | 'better' | null): string | null {
  if (change === 'worse') return 'worse than last run'
  if (change === 'better') return 'better than last run'
  return null
}
