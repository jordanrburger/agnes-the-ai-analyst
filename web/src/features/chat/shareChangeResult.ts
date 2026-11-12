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
  endsBefore: string | null
  endsAfter: string | null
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
  return {
    key,
    label: name,
    before: level(raw.before),
    after: level(raw.after),
    endsBefore: level(raw.ends_before),
    endsAfter: level(raw.ends_after),
  }
}

const instant = (value: string | null | undefined): number | null =>
  value ? Date.parse(value) : null

export const sameEnd = (a: string | null | undefined, b: string | null | undefined): boolean =>
  instant(a) === instant(b)

export const endChanged = (entry: ShareEntry): boolean =>
  !sameEnd(entry.endsBefore, entry.endsAfter)

export const levelChanged = (entry: ShareEntry): boolean => entry.before !== entry.after

const changed = (entries: unknown, keyField: 'id' | 'email'): ShareEntry[] =>
  (Array.isArray(entries) ? entries : [])
    .map((raw) => entryOf(raw, keyField))
    .filter(
      (entry): entry is ShareEntry => entry !== null && (levelChanged(entry) || endChanged(entry)),
    )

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

interface Person {
  email: string
  level: string
  ends_at?: string | null
}

const userLevels = (state: ShareState): Map<string, Person> =>
  new Map(
    (state.users ?? []).flatMap((u) =>
      u.email ? [[u.email.toLowerCase(), { email: u.email, level: u.level }] as const] : [],
    ),
  )

const userEnds = (state: ShareState): Map<string, string | null> =>
  new Map(
    (state.users ?? []).flatMap((u) =>
      u.email ? [[u.email.toLowerCase(), u.ends_at ?? null] as const] : [],
    ),
  )

const groupEnd = (state: ShareState, id: string): string | null =>
  state.group_ends?.[id]?.ends_at ?? null

export const revertShares = (state: ShareState, change: ShareChange): SetShares | 'changed' => {
  const people = userLevels(state)
  const peopleEnds = userEnds(state)
  const drifted =
    change.groups.some(
      (g) =>
        (levelChanged(g) && groupLevel(state, g.key) !== g.after) ||
        (endChanged(g) && !sameEnd(groupEnd(state, g.key), g.endsAfter)),
    ) ||
    change.users.some(
      (u) =>
        (people.get(u.key.toLowerCase())?.level ?? null) !== u.after ||
        (endChanged(u) && !sameEnd(peopleEnds.get(u.key.toLowerCase()), u.endsAfter)),
    )
  if (drifted) return 'changed'
  const body: SetShares = {
    confirm_broad_share: false,
    expected_share_generation: state.share_generation ?? null,
  }
  const roleGroups = change.groups.filter(levelChanged)
  if (roleGroups.length > 0) {
    const ids = new Set(state.group_ids ?? [])
    const levels: Record<string, string> = { ...state.levels }
    const removed: string[] = []
    for (const group of roleGroups) {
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
  const endGroups = change.groups.filter(
    (g) => endChanged(g) && !(levelChanged(g) && g.before === null),
  )
  if (endGroups.length > 0) {
    body.group_ends_at = Object.fromEntries(endGroups.map((g) => [g.key, g.endsBefore]))
  }
  if (change.users.length > 0) {
    for (const user of change.users) {
      const key = user.key.toLowerCase()
      if (user.before === null) {
        people.delete(key)
        continue
      }
      const person: Person = { email: people.get(key)?.email ?? user.key, level: user.before }
      if (endChanged(user)) person.ends_at = user.endsBefore
      people.set(key, person)
    }
    body.users = [...people.values()]
  }
  return body
}
