import type { Definition, EditOp } from '../types'

export const WORKING_COPY_STORAGE_PREFIX = 'agnes.workflows.working-copy.'
export const PROPOSALS_STORAGE_PREFIX = 'agnes.workflows.designer-proposals.'
export const PROPOSALS_KEPT = 50

export interface StoredUnit {
  size: number
  turn?: string
  grouped?: boolean
}

export interface StoredCopy {
  head: number
  from: number
  definition?: Definition
  edited?: boolean
  madeOn?: { version: number; count: number }
  ops: EditOp[]
  units: StoredUnit[]
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const version = (value: unknown): value is number =>
  typeof value === 'number' && Number.isInteger(value) && value > 0

const unitOf = (value: unknown): StoredUnit | null => {
  if (!isRecord(value) || !version(value.size)) return null
  return {
    size: value.size,
    ...(typeof value.turn === 'string' && value.turn ? { turn: value.turn } : {}),
    ...(value.grouped === true ? { grouped: true } : {}),
  }
}

const madeOnOf = (
  value: unknown,
  head: number,
  total: number,
): { version: number; count: number } | undefined => {
  if (!isRecord(value) || !version(value.version) || !version(value.count)) return undefined
  if (value.version > head || value.count > total) return undefined
  return { version: value.version, count: value.count }
}

export function parseCopy(raw: string | null): StoredCopy | null {
  if (!raw) return null
  try {
    const value: unknown = JSON.parse(raw)
    if (!isRecord(value) || !version(value.head) || !version(value.from)) return null
    if (!Array.isArray(value.ops) || !Array.isArray(value.units)) return null
    const ops = value.ops as unknown[]
    if (!ops.every((op) => isRecord(op) && typeof op.op === 'string')) return null
    const units = (value.units as unknown[]).map(unitOf)
    if (units.some((unit) => unit === null)) return null
    const kept = units as StoredUnit[]
    if (kept.reduce((sum, unit) => sum + unit.size, 0) !== ops.length) return null
    const definition = isRecord(value.definition) ? (value.definition as Definition) : undefined
    const edited = value.edited === true
    const madeOn = madeOnOf(value.madeOn, value.head, ops.length)
    if (ops.length === 0 && !edited) return null
    return {
      head: value.head,
      from: value.from,
      ...(definition ? { definition } : {}),
      ...(edited ? { edited } : {}),
      ...(madeOn ? { madeOn } : {}),
      ops: ops as EditOp[],
      units: kept,
    }
  } catch {
    return null
  }
}

export function readCopy(artifactId: string): StoredCopy | null {
  try {
    return parseCopy(window.sessionStorage.getItem(WORKING_COPY_STORAGE_PREFIX + artifactId))
  } catch {
    return null
  }
}

export function saveCopy(artifactId: string, copy: StoredCopy | null): void {
  try {
    const key = WORKING_COPY_STORAGE_PREFIX + artifactId
    if (copy) window.sessionStorage.setItem(key, JSON.stringify(copy))
    else window.sessionStorage.removeItem(key)
  } catch {
    return
  }
}

function proposals(artifactId: string): string[] {
  try {
    const value: unknown = JSON.parse(
      window.sessionStorage.getItem(PROPOSALS_STORAGE_PREFIX + artifactId) ?? '[]',
    )
    return Array.isArray(value) ? value.filter((id): id is string => typeof id === 'string') : []
  } catch {
    return []
  }
}

export function proposalTaken(artifactId: string, id: string): boolean {
  return proposals(artifactId).includes(id)
}

export function takeProposal(artifactId: string, id: string): void {
  try {
    const kept = [...proposals(artifactId).filter((other) => other !== id), id].slice(
      -PROPOSALS_KEPT,
    )
    window.sessionStorage.setItem(PROPOSALS_STORAGE_PREFIX + artifactId, JSON.stringify(kept))
  } catch {
    return
  }
}
