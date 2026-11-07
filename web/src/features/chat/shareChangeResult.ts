import { LEVELS } from '../share-dialog/model'
import { SERVERS, bareName } from './artifactResult'
import type { SetShares, ShareState } from './artifactsApi'
import type { ToolPart } from './model'
import { unwrapped } from './toolText'

export interface ShareEntry {
  key: string
  label: string
  before: string | null
  after: string | null
}

export interface ShareChange {
  artifactId: string
  groups: ShareEntry[]
  users: ShareEntry[]
  restorable: boolean
}

const TOOLS = new Set(['artifact_share', 'artifact_unshare'])

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const level = (value: unknown): string | null => (typeof value === 'string' && value ? value : null)

const entryOf = (raw: unknown, keyField: 'id' | 'email'): ShareEntry | null => {
  if (!isRecord(raw)) return null
  const key = raw[keyField]
  if (typeof key !== 'string' || !key) return null
  const name = typeof raw.name === 'string' && raw.name.trim() ? raw.name : key
  return { key, label: name, before: level(raw.before), after: level(raw.after) }
}

const changed = (entries: unknown, keyField: 'id' | 'email'): ShareEntry[] =>
  (Array.isArray(entries) ? entries : [])
    .map((raw) => entryOf(raw, keyField))
    .filter((entry): entry is ShareEntry => entry !== null && entry.before !== entry.after)

export const shareChangeOf = (part: ToolPart): ShareChange | null => {
  if (part.state !== 'output-available' || part.result === undefined) return null
  if (!SERVERS.some((prefix) => part.tool.startsWith(prefix))) return null
  if (!TOOLS.has(bareName(part.tool))) return null
  const out = unwrapped(part.result)
  if (!isRecord(out) || !isRecord(out.undo)) return null
  const { artifact_id: artifactId, groups, users, restorable } = out.undo
  if (typeof artifactId !== 'string' || !artifactId) return null
  const change = {
    artifactId,
    groups: changed(groups, 'id'),
    users: changed(users, 'email'),
    restorable: restorable !== false,
  }
  return change.groups.length + change.users.length > 0 ? change : null
}

export const roleLabel = (value: string | null): string =>
  value === null
    ? 'No access'
    : (LEVELS.find(([key]) => key === value)?.[1] ?? value.charAt(0).toUpperCase() + value.slice(1))

const groupLevel = (state: ShareState, id: string): string | null =>
  state.levels?.[id] ?? ((state.group_ids ?? []).includes(id) ? 'read' : null)

const userLevels = (state: ShareState): Map<string, { email: string; level: string }> =>
  new Map(
    (state.users ?? []).flatMap((u) =>
      u.email ? [[u.email.toLowerCase(), { email: u.email, level: u.level }] as const] : [],
    ),
  )

export const revertShares = (state: ShareState, change: ShareChange): SetShares | 'changed' => {
  const people = userLevels(state)
  const drifted =
    change.groups.some((g) => groupLevel(state, g.key) !== g.after) ||
    change.users.some((u) => (people.get(u.key.toLowerCase())?.level ?? null) !== u.after)
  if (drifted) return 'changed'
  const body: SetShares = {
    confirm_broad_share: false,
    expected_share_generation: state.share_generation ?? null,
  }
  if (change.groups.length > 0) {
    const ids = new Set(state.group_ids ?? [])
    const levels: Record<string, string> = { ...state.levels }
    const removed: string[] = []
    for (const group of change.groups) {
      delete levels[group.key]
      if (group.before === null) {
        ids.delete(group.key)
        removed.push(group.key)
        continue
      }
      ids.add(group.key)
      if (group.before !== 'read') levels[group.key] = group.before
    }
    body.group_ids = [...ids]
    body.levels = levels
    if (removed.length > 0) body.remove_group_ids = removed
  }
  if (change.users.length > 0) {
    for (const user of change.users) {
      const key = user.key.toLowerCase()
      if (user.before === null) people.delete(key)
      else people.set(key, { email: people.get(key)?.email ?? user.key, level: user.before })
    }
    body.users = [...people.values()]
  }
  return body
}
