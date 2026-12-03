import { audienceExceededMessage, statusMessage } from '../../api/errorMessages'
import {
  SHARING_PENDING,
  SHARING_PENDING_HELP,
  sharingTooltip,
  type SharingLevel,
} from '../../patterns/sharing'
import { pluralWord, pluralize } from '../../patterns/pluralize'
import { endErrorMessage, hasEnded } from '../artifact-detail/accessEnds'

const END_ERRORS = [
  'invalid_access_end',
  'access_end_in_past',
  'access_end_without_access',
  'access_end_owner_only',
]

export type ShareLevel = 'read' | 'contribute' | 'manage'

export interface ShareGroup {
  id: string
  name: string
  is_everyone: boolean
  key?: string
}

export function sharedGroupNames(groups: readonly ShareGroup[]): Set<string> {
  const seen = new Set<string>()
  const shared = new Set<string>()
  for (const group of groups) {
    const name = group.name.toLowerCase()
    if (seen.has(name)) shared.add(name)
    seen.add(name)
  }
  return shared
}

export interface DeclinedShare {
  group_id: string
  group_name?: string | null
  decided_by_name?: string | null
  decided_at?: string | null
  note?: string | null
}

export interface ShareState {
  group_ids?: string[]
  pending_group_ids?: string[]
  declined?: DeclinedShare[] | null
  locked_groups?: { group_id: string; name: string }[] | null
  levels?: Record<string, string> | null
  users?:
    | {
        user_id: string
        email?: string | null
        name?: string | null
        level?: string | null
        ends_at?: string | null
        data_approval?: { id: string; state: string } | null
      }[]
    | null
  group_ends?: Record<string, { ends_at: string; ended?: boolean }> | null
  audience?: string | null
  visibility?: string
  share_generation?: number | null
}

export interface LinkVersion {
  /** The version on screen. */
  showing: number
  /** The version the plain link opens. */
  current: number
  /** Whether `current` is also the newest version. */
  currentIsNewest: boolean
  /** The reader link pinned to `showing`. */
  url: string
}

export interface OpenRequest {
  resourceType: string
  resourceId: string
  title?: string
  note?: string
  approvalRequired?: boolean
  draft?: boolean
  isAdmin?: boolean
  usable?: boolean
  linkUrl?: string | null
  linkTitle?: string | null
  /** Set while the person reads a version other than the one the link opens. */
  linkVersion?: LinkVersion | null
  publicLinks?: boolean
  instanceName?: string | null
  linkPassword?: boolean
  linkCollaborators?: LinkCollaborators | null
  linkOwner?: ShareOwner | null
  editPeople?: boolean
}

export interface SharePerson {
  id: string
  email: string
  name: string
  level: string
  endsAt?: string | null
}

export interface Model {
  agent: boolean
  approval: boolean
  artifact: boolean
  levelOptions: readonly (readonly [string, string])[]
  groups: ShareGroup[]
  granted: string[]
  pending: string[]
  declined: DeclinedShare[]
  locked: { id: string; name: string }[]
  levelsAtOpen: Record<string, string>
  editPeople: boolean
  people: SharePerson[]
  peopleAtOpen: SharePerson[]
  audience: string | null
  removed: Record<string, true>
  cleared: Record<string, true>
  added: string[]
  levels: Record<string, string>
  groupEnds: Record<string, string | null>
  groupEndsAtOpen: Record<string, string | null>
  generation: number | null
}

export const EVERYONE = 'everyone'
export const LEVELS: [ShareLevel, string][] = [
  ['read', 'Reader'],
  ['contribute', 'Commenter'],
  ['manage', 'Editor'],
]
export const COLLECTION_LEVELS: [string, string][] = [
  ['read', 'Reader'],
  ['edit', 'Editor'],
]

export function levelOptionsFor(resourceType: string): readonly (readonly [string, string])[] {
  if (resourceType === 'artifact') return LEVELS
  if (resourceType === 'collection') return COLLECTION_LEVELS
  return []
}

function peopleOf(state: ShareState): SharePerson[] {
  return (state.users ?? []).map((u) => ({
    id: u.user_id,
    email: u.email ?? '',
    name: u.name || u.email || u.user_id,
    level: u.level || 'read',
    endsAt: u.ends_at ?? null,
  }))
}

function rebasePeople(model: Model, fresh: SharePerson[]): SharePerson[] {
  const before = new Map(model.peopleAtOpen.map((p) => [p.id, p]))
  const saved = new Map(fresh.map((p) => [p.id, p]))
  const kept = model.people.flatMap((p): SharePerson[] => {
    const was = before.get(p.id)
    const now = saved.get(p.id)
    const levelEdited = !was || was.level !== p.level
    const endEdited = was ? !sameMoment(was.endsAt, p.endsAt) : Boolean(p.endsAt)
    if (!now) return was && !levelEdited && !endEdited ? [] : [p]
    return [
      {
        ...now,
        level: levelEdited ? p.level : now.level,
        endsAt: endEdited ? (p.endsAt ?? null) : (now.endsAt ?? null),
      },
    ]
  })
  const known = new Set([...before.keys(), ...model.people.map((p) => p.id)])
  return [...kept, ...fresh.filter((p) => !known.has(p.id))]
}

function rebaseRecord<T>(
  local: Record<string, T>,
  before: Record<string, T>,
  fresh: Record<string, T>,
  empty: T,
): Record<string, T> {
  const out = { ...fresh }
  for (const key of new Set([...Object.keys(local), ...Object.keys(before)])) {
    const mine = local[key] ?? empty
    if (mine !== (before[key] ?? empty)) out[key] = mine
  }
  return out
}

function sameMoment(a: string | null | undefined, b: string | null | undefined): boolean {
  return (a ?? null) === (b ?? null)
}

export function withArrivals(model: Model, state: ShareState): Model {
  if (!model.artifact) return model
  const generation = state.share_generation ?? null
  if (generation !== null && model.generation !== null && generation < model.generation)
    return model
  const locked = (state.locked_groups ?? []).map((lg) => ({ id: lg.group_id, name: lg.name }))
  const lockedIds = new Set(locked.map((l) => l.id))
  const shareable = new Set(model.groups.map((g) => g.id))
  const granted = [
    ...new Set([...(state.group_ids ?? []), ...Object.keys(state.levels ?? {})]),
  ].filter((g) => shareable.has(g) && !lockedIds.has(g))
  const groupEnds = Object.fromEntries(
    Object.entries(state.group_ends ?? {}).map(([g, end]) => [g, end.ends_at]),
  )
  const fresh = peopleOf(state)
  return {
    ...model,
    granted,
    locked,
    audience: state.audience ?? null,
    added: model.added.filter((g) => !granted.includes(g)),
    removed: Object.fromEntries(
      Object.entries(model.removed).filter(
        ([g]) => granted.includes(g) || model.pending.includes(g),
      ),
    ),
    levels: rebaseRecord(model.levels, model.levelsAtOpen, state.levels ?? {}, 'read'),
    levelsAtOpen: { ...state.levels },
    people: rebasePeople(model, fresh),
    peopleAtOpen: fresh,
    groupEnds: rebaseRecord(model.groupEnds, model.groupEndsAtOpen, groupEnds, null),
    groupEndsAtOpen: groupEnds,
    generation: generation ?? model.generation,
  }
}

export function newModel(opts: OpenRequest, groups: ShareGroup[], state: ShareState): Model {
  const shareable = new Set(groups.map((g) => g.id))
  const locked = (state.locked_groups ?? []).map((lg) => ({ id: lg.group_id, name: lg.name }))
  const lockedIds = new Set(locked.map((l) => l.id))
  const onlyShareable = (ids: string[] | undefined) =>
    (ids ?? []).filter((g) => shareable.has(g) && !lockedIds.has(g))
  const agent = opts.resourceType === 'agent' || !!opts.usable
  const artifact = opts.resourceType === 'artifact'
  const people = peopleOf(state)
  const groupEnds = Object.fromEntries(
    Object.entries(artifact ? (state.group_ends ?? {}) : {}).map(([g, end]) => [g, end.ends_at]),
  )
  return {
    agent,
    approval: !!opts.approvalRequired,
    artifact,
    levelOptions: levelOptionsFor(opts.resourceType),
    groups,
    granted: onlyShareable([
      ...new Set([...(state.group_ids ?? []), ...Object.keys(state.levels ?? {})]),
    ]),
    pending: onlyShareable(state.pending_group_ids),
    declined: agent ? [...(state.declined ?? [])] : [],
    locked,
    levelsAtOpen: { ...state.levels },
    editPeople: artifact && !!opts.editPeople,
    people,
    peopleAtOpen: people,
    audience: artifact ? (state.audience ?? null) : null,
    removed: {},
    cleared: {},
    added: [],
    levels: { ...state.levels },
    groupEnds,
    groupEndsAtOpen: { ...groupEnds },
    generation: artifact ? (state.share_generation ?? null) : null,
  }
}

export function endKey(m: Model, id: string): string {
  return isEveryoneId(m, id) ? EVERYONE : id
}

export function groupEndsBody(m: Model): Record<string, string | null> | null {
  if (!m.artifact) return null
  const live = new Set([...m.granted.filter((g) => !m.removed[g]), ...m.added])
  const body: Record<string, string | null> = {}
  for (const id of live) {
    const key = endKey(m, id)
    const now = m.groupEnds[key] ?? null
    if (now !== (m.groupEndsAtOpen[key] ?? null)) body[key] = now
  }
  return Object.keys(body).length > 0 ? body : null
}

export function setGroupEnds(m: Model, id: string, endsAt: string | null): Model {
  return { ...m, groupEnds: { ...m.groupEnds, [endKey(m, id)]: endsAt } }
}

export function setPersonEnds(m: Model, id: string, endsAt: string | null): Model {
  return { ...m, people: m.people.map((p) => (p.id === id ? { ...p, endsAt } : p)) }
}

function personEndChanged(m: Model, p: SharePerson): boolean {
  const before = m.peopleAtOpen.find((held) => held.id === p.id)
  return (p.endsAt ?? null) !== (before?.endsAt ?? null)
}

export function endChangeOf(m: Model): { name: string; endsAt: string | null } | null {
  const c = changes(m)
  const other =
    c.asks +
    c.gives +
    c.removes +
    c.withdraws +
    c.levels +
    c.peopleAdded +
    c.peopleRemoved +
    c.peopleLevels
  const people = m.people.filter(
    (p) => m.peopleAtOpen.some((held) => held.id === p.id) && personEndChanged(m, p),
  )
  const groups = Object.entries(groupEndsBody(m) ?? {})
  if (other > 0 || people.length + groups.length !== 1) return null
  const person = people[0]
  if (person) return { name: person.name, endsAt: person.endsAt ?? null }
  const group = groups[0]
  if (!group) return null
  const [key, endsAt] = group
  return { name: key === EVERYONE ? 'Everyone' : (groupName(m, key) ?? 'this group'), endsAt }
}

export function groupName(m: Model, id: string): string | null {
  const g = m.groups.find((x) => x.id === id)
  if (!g) return null
  return g.is_everyone ? 'Everyone' : g.name
}

export function isEveryoneId(m: Model, id: string): boolean {
  return id === EVERYONE || !!m.groups.find((g) => g.id === id)?.is_everyone
}

const MAX_NAMED_GROUPS = 3

export interface ShareOwner {
  name: string
  you: boolean
}

export interface LinkGroup {
  id: string
  name: string
}

export interface LinkCollaborators {
  people: number
  groups: LinkGroup[]
}

export interface LinkReach {
  instanceName: string
  publicLinks: boolean
  password: boolean
  owner?: ShareOwner | null
  collaborators?: LinkCollaborators | null
}

export const ownerWord = (owner?: ShareOwner | null): string =>
  owner?.you ? 'You' : owner?.name || 'the owner'

export function savedAudience(m: Model, reach: LinkReach, now = Date.now()): string {
  const words = (level: SharingLevel, ownerName?: string) =>
    sharingTooltip(level, { instanceName: reach.instanceName, ownerName }).replace(/\.$/, '')
  if (m.audience === 'public_link' && reach.publicLinks)
    return reach.password ? 'Anyone with the link and the password' : words('public')
  const live = (id: string) => !hasEnded(m.groupEndsAtOpen[endKey(m, id)], now)
  const granted = m.granted.filter(live)
  const locked = m.locked.filter((g) => live(g.id))
  const everyone =
    m.audience === 'everyone' ||
    granted.some((id) => isEveryoneId(m, id)) ||
    locked.some((g) => isEveryoneId(m, g.id))
  if (everyone) return words('everyone')
  const byId = new Map<string, string | null>([
    ...granted.map((id): [string, string | null] => [id, groupName(m, id)]),
    ...locked.map((g): [string, string | null] => [g.id, g.name]),
    ...(reach.collaborators?.groups ?? []).map((g): [string, string | null] => [g.id, g.name]),
  ])
  const named = [...byId.values()].filter((name): name is string => Boolean(name))
  const unnamed = byId.size - named.length
  const names = [
    ...named,
    ...(unnamed ? [unnamed === 1 ? 'a group' : `${unnamed} other groups`] : []),
  ]
  const people =
    m.peopleAtOpen.filter((p) => !hasEnded(p.endsAt, now)).length +
    (reach.collaborators?.people ?? 0)
  const parts = [
    ...(byId.size > MAX_NAMED_GROUPS ? [pluralize(byId.size, 'group', 'groups')] : names),
    ...(people ? [pluralize(people, 'person', 'people')] : []),
    ...(reach.collaborators === null ? ['the people who can edit it'] : []),
  ]
  if (parts.length) return joinNames([ownerWord(reach.owner), ...parts])
  return words('private', reach.owner?.you ? undefined : reach.owner?.name)
}

export type Tone = 'neutral' | 'info' | 'warn' | 'danger'
export type Act = 'remove' | 'undo-remove' | 'undo-add' | 'ask' | 'dismiss' | 'undo-dismiss'

export interface Row {
  id: string
  kind: 'added' | 'pending' | 'declined' | 'granted' | 'locked'
  name: string
  status: string
  tone: Tone
  meta: string
  quote: string
  noReason: boolean
  removing: boolean
  level: string | null
  actions: { act: Act; label: string; quiet?: boolean }[]
}

function row(r: Partial<Row> & Pick<Row, 'id' | 'kind' | 'name' | 'status' | 'tone'>): Row {
  return { meta: '', quote: '', noReason: false, removing: false, level: null, actions: [], ...r }
}

export function buildRows(m: Model, describeTime: (iso: string) => string = (iso) => iso): Row[] {
  const rows: Row[] = []
  const declinedBy = new Map(m.declined.map((d) => [d.group_id, d]))
  for (const id of m.added) {
    const everyone = isEveryoneId(m, id)
    const again = declinedBy.get(id)
    rows.push(
      row({
        id,
        kind: 'added',
        name: groupName(m, id) || again?.group_name || 'A group',
        status: again ? 'Will ask again' : m.approval ? 'Will ask' : 'New',
        tone: 'info',
        meta: m.approval
          ? everyone
            ? 'Every account, now and later · an admin takes a closer look at this one'
            : 'An admin reviews it after you save'
          : everyone
            ? 'Every account, including people who join later'
            : '',
        level: m.levelOptions.length > 0 && !everyone ? m.levels[id] || 'read' : null,
        quote: again?.note ? again.note.trim() : '',
        actions: [{ act: 'undo-add', label: again ? 'Undo' : 'Remove' }],
      }),
    )
  }
  for (const id of m.pending) {
    const gone = !!m.removed[id]
    rows.push(
      row({
        id,
        kind: 'pending',
        name: groupName(m, id) || id,
        removing: gone,
        status: gone ? 'Will be withdrawn' : SHARING_PENDING,
        tone: gone ? 'neutral' : 'warn',
        meta: gone ? 'The request is withdrawn when you save' : SHARING_PENDING_HELP,
        actions: [
          gone ? { act: 'undo-remove', label: 'Undo' } : { act: 'remove', label: 'Withdraw' },
        ],
      }),
    )
  }
  const hasIt = new Set([...m.granted, ...m.locked.map((l) => l.id)])
  for (const d of m.declined) {
    if (m.added.includes(d.group_id) || hasIt.has(d.group_id)) continue
    const name = d.group_name || groupName(m, d.group_id) || 'A group'
    if (m.cleared[d.group_id]) {
      rows.push(
        row({
          id: d.group_id,
          kind: 'declined',
          name,
          removing: true,
          status: 'Will be cleared',
          tone: 'neutral',
          meta: 'Cleared from this list when you save',
          actions: [{ act: 'undo-dismiss', label: 'Undo' }],
        }),
      )
      continue
    }
    const who = d.decided_by_name ? `Declined by ${d.decided_by_name}` : 'Declined by an admin'
    rows.push(
      row({
        id: d.group_id,
        kind: 'declined',
        name,
        status: 'Declined',
        tone: 'danger',
        meta: who + (d.decided_at ? ` · ${describeTime(d.decided_at)}` : ''),
        quote: d.note ? d.note.trim() : '',
        noReason: !d.note,
        actions: [
          ...(groupName(m, d.group_id) ? [{ act: 'ask' as const, label: 'Ask again' }] : []),
          { act: 'dismiss' as const, label: 'Got it', quiet: true },
        ],
      }),
    )
  }
  for (const id of m.granted) {
    const gone = !!m.removed[id]
    const everyone = isEveryoneId(m, id)
    rows.push(
      row({
        id,
        kind: 'granted',
        name: groupName(m, id) || id,
        removing: gone,
        status: gone ? 'Will lose access' : m.agent ? 'Can use' : 'Can see',
        tone: gone ? 'danger' : 'neutral',
        meta: gone
          ? 'Removed when you save'
          : everyone
            ? 'Every account, including people who join later'
            : '',
        level: m.levelOptions.length > 0 && !everyone && !gone ? m.levels[id] || 'read' : null,
        actions: [
          gone
            ? { act: 'undo-remove', label: 'Undo' }
            : { act: 'remove', label: 'Remove', quiet: true },
        ],
      }),
    )
  }
  if (m.audience) {
    rows.push(
      row({
        id: 'audience',
        kind: 'locked',
        name:
          m.audience === 'public_link' ? 'Anyone with the link' : 'Everyone in the organization',
        status: 'Can see',
        tone: 'neutral',
        meta: "Set in this artifact's own settings, not here",
      }),
    )
  }
  for (const p of m.editPeople ? [] : m.people) {
    rows.push(
      row({
        id: `user:${p.id}`,
        kind: 'locked',
        name: p.name,
        status: LEVELS.find(([v]) => v === p.level)?.[1] ?? 'Reader',
        tone: 'neutral',
        meta: "Shared with them directly · change it in this artifact's own settings",
      }),
    )
  }
  for (const l of m.locked) {
    rows.push(
      row({
        id: l.id,
        kind: 'locked',
        name: l.name,
        status: m.agent ? 'Can use' : 'Can see',
        tone: 'neutral',
        meta: m.agent
          ? 'Added by an admin · only an admin can remove it'
          : "Shared by someone else · you can't change it here",
      }),
    )
  }
  return rows
}

export interface Changes {
  asks: number
  gives: number
  removes: number
  withdraws: number
  levels: number
  clears: number
  peopleAdded: number
  peopleRemoved: number
  peopleLevels: number
}

export function changes(m: Model): Changes {
  const removedGranted = m.granted.filter((g) => m.removed[g])
  const withdrawn = m.pending.filter((g) => m.removed[g])
  const levelChanges =
    m.levelOptions.length > 0
      ? m.granted.filter(
          (g) => !m.removed[g] && (m.levels[g] || 'read') !== (m.levelsAtOpen[g] || 'read'),
        )
      : []
  return {
    asks: m.approval ? m.added.length : 0,
    gives: m.approval ? 0 : m.added.length,
    removes: removedGranted.length,
    withdraws: withdrawn.length,
    levels: levelChanges.length,
    clears: clearedDeclines(m).length,
    ...peopleChanges(m),
  }
}

export function endChanges(m: Model): number {
  const people = m.people.filter(
    (p) => m.peopleAtOpen.some((held) => held.id === p.id) && personEndChanged(m, p),
  ).length
  return people + Object.keys(groupEndsBody(m) ?? {}).length
}

export function peopleChanges(
  m: Model,
): Pick<Changes, 'peopleAdded' | 'peopleRemoved' | 'peopleLevels'> {
  const before = new Map(m.peopleAtOpen.map((p) => [p.id, p.level]))
  const now = new Set(m.people.map((p) => p.id))
  return {
    peopleAdded: m.people.filter((p) => !before.has(p.id)).length,
    peopleRemoved: m.peopleAtOpen.filter((p) => !now.has(p.id)).length,
    peopleLevels: m.people.filter((p) => before.has(p.id) && before.get(p.id) !== p.level).length,
  }
}

export function peopleDirty(m: Model): boolean {
  const c = peopleChanges(m)
  return (
    c.peopleAdded + c.peopleRemoved + c.peopleLevels > 0 ||
    m.people.some((p) => personEndChanged(m, p))
  )
}

export function groupsDirty(m: Model): boolean {
  const c = changes(m)
  return c.asks + c.gives + c.removes + c.withdraws + c.levels > 0
}

export function peopleBody(
  m: Model,
): { email: string; level: string; ends_at?: string | null }[] | null {
  return peopleDirty(m) ? everyPerson(m) : null
}

export function everyPerson(m: Model) {
  return m.people.map((p) => ({
    email: p.email,
    level: p.level,
    ...(personEndChanged(m, p) ? { ends_at: p.endsAt ?? null } : {}),
  }))
}

export function addPerson(m: Model, person: SharePerson): Model {
  if (m.people.some((p) => p.id === person.id)) return m
  const held = m.peopleAtOpen.find((p) => p.id === person.id)
  return {
    ...m,
    people: [...m.people, held ? { ...person, endsAt: held.endsAt ?? null } : person],
  }
}

export function setPersonLevel(m: Model, id: string, level: string): Model {
  return { ...m, people: m.people.map((p) => (p.id === id ? { ...p, level } : p)) }
}

export function removePerson(m: Model, id: string): Model {
  return { ...m, people: m.people.filter((p) => p.id !== id) }
}

export function clearedDeclines(m: Model): string[] {
  return m.declined.map((d) => d.group_id).filter((g) => m.cleared[g] && !m.added.includes(g))
}

export function needsSharingSave(m: Model): boolean {
  return groupsDirty(m) || peopleDirty(m) || groupEndsBody(m) !== null
}

export function joinNames(list: string[]): string {
  if (list.length <= 1) return list.join('')
  return `${list.slice(0, -1).join(', ')} and ${list[list.length - 1]}`
}

export function desiredGroupIds(m: Model): string[] {
  const keep = (g: string) => !m.removed[g]
  return [...new Set([...m.granted.filter(keep), ...m.pending.filter(keep), ...m.added])]
}

export interface Summary {
  text: string
  dirty: boolean
  saveLabel: string
}

export function audienceWords(m: Model, ids: string[]): string {
  const everyone = ids.some((g) => isEveryoneId(m, g))
  const others = ids.length - (everyone ? 1 : 0)
  return [
    ...(everyone ? ['Everyone'] : []),
    ...(others ? [pluralize(others, 'group', 'groups')] : []),
  ].join(' and ')
}

export function audienceCount(m: Model): string {
  const shared = [...m.granted.filter((g) => !m.removed[g]), ...m.locked.map((g) => g.id)]
  const waiting = m.pending.filter((g) => !m.removed[g])
  const people = m.editPeople ? m.people.length : 0
  return [
    shared.length ? audienceWords(m, shared) : null,
    people ? pluralize(people, 'person', 'people') : null,
    waiting.length ? `${audienceWords(m, waiting)} ${SHARING_PENDING.toLowerCase()}` : null,
  ]
    .filter(Boolean)
    .join(' · ')
}

export function changeSummary(m: Model): Summary {
  const c = changes(m)
  const whom = audienceWords(m, m.added)
  const parts: string[] = []
  if (c.asks) parts.push(`asks an admin about ${whom}`)
  if (c.gives) parts.push(`gives ${whom} access`)
  if (c.removes) parts.push(`removes ${pluralize(c.removes, 'group', 'groups')}`)
  if (c.withdraws) parts.push(`withdraws ${pluralize(c.withdraws, 'request', 'requests')}`)
  if (c.levels) parts.push(`changes access for ${pluralize(c.levels, 'group', 'groups')}`)
  if (c.peopleAdded) parts.push(`adds ${pluralize(c.peopleAdded, 'person', 'people')}`)
  if (c.peopleRemoved) parts.push(`removes ${pluralize(c.peopleRemoved, 'person', 'people')}`)
  if (c.peopleLevels)
    parts.push(`changes the role of ${pluralize(c.peopleLevels, 'person', 'people')}`)
  if (c.clears) parts.push(`clears ${pluralize(c.clears, 'decline', 'declines')}`)
  const ends = endChanges(m)
  if (ends) parts.push(`changes ${pluralize(ends, 'access end date', 'access end dates')}`)
  const dirty = parts.length > 0
  let text = dirty ? `Saving ${joinNames(parts)}.` : 'No changes yet.'
  if (c.asks) text += " You'll get a notification when an admin decides."
  else if (
    (c.removes || c.peopleRemoved) &&
    !desiredGroupIds(m).length &&
    !m.locked.length &&
    !m.people.length &&
    !m.audience
  )
    text += m.agent ? ' Only you will be able to use it.' : ' Only you will see it.'
  return {
    text,
    dirty,
    saveLabel: c.asks ? (c.asks === 1 ? 'Send request' : `Send ${c.asks} requests`) : 'Save',
  }
}

export function availableGroups(m: Model, query: string): ShareGroup[] {
  const listed = new Set([
    ...m.granted,
    ...m.pending,
    ...m.added,
    ...m.locked.map((l) => l.id),
    ...m.declined.map((d) => d.group_id),
  ])
  const q = query.trim().toLowerCase()
  return m.groups
    .filter(
      (g) =>
        !listed.has(g.id) &&
        (!q || g.name.toLowerCase().includes(q) || (g.key ?? '').toLowerCase().includes(q)),
    )
    .sort((a, b) => Number(b.is_everyone) - Number(a.is_everyone))
}

export function applyAct(m: Model, act: Act, id: string): Model {
  if (act === 'remove') return { ...m, removed: { ...m.removed, [id]: true } }
  if (act === 'undo-remove') {
    const removed = { ...m.removed }
    delete removed[id]
    return { ...m, removed }
  }
  if (act === 'undo-add') return { ...m, added: m.added.filter((g) => g !== id) }
  if (act === 'dismiss') return { ...m, cleared: { ...m.cleared, [id]: true } }
  if (act === 'undo-dismiss') {
    const cleared = { ...m.cleared }
    delete cleared[id]
    return { ...m, cleared }
  }
  if (act === 'ask') return m.added.includes(id) ? m : { ...m, added: [...m.added, id] }
  return m
}

export function addGroup(m: Model, id: string): Model {
  return m.added.includes(id) ? m : { ...m, added: [...m.added, id] }
}

export function noteLines(opts: OpenRequest): { text: string; warn?: boolean }[] {
  if (opts.resourceType !== 'agent') return opts.note ? [{ text: opts.note }] : []
  const lines: { text: string; warn?: boolean }[] = [
    {
      text:
        "Members can chat with it and see how it's set up, but not change it. It answers each of them with their own access, limited to what you attached." +
        (opts.approvalRequired ? " Later edits don't need a new approval." : ''),
    },
  ]
  if (opts.draft) lines.push({ text: 'Saving shares it and marks it ready.' })
  return lines
}

export function needsMarkReady(opts: OpenRequest, m: Model): boolean {
  return opts.resourceType === 'agent' && !!opts.draft && m.added.length > 0
}

export function notReadyToPublish(e: unknown): boolean {
  const detail = e && typeof e === 'object' ? (e as { detail?: unknown }).detail : undefined
  return (
    !!detail &&
    typeof detail === 'object' &&
    (detail as { code?: unknown }).code === 'agent_not_ready_to_publish'
  )
}

function friendlySaveError(status: number, detail: unknown): string {
  const code =
    typeof detail === 'string'
      ? detail
      : detail &&
          typeof detail === 'object' &&
          typeof (detail as { error?: unknown }).error === 'string'
        ? (detail as { error: string }).error
        : ''
  if (code === 'unknown_user')
    return peopleSaveError(detail) ?? "Sharing couldn't be saved. Try again."
  if (code === 'group_not_shareable') return "You can only share with groups you're in."
  if (code === 'agent_not_ready')
    return 'Mark this agent ready before you share it with anyone new.'
  if (status === 403) return "You can't change sharing for this agent."
  if (status === 409 && typeof detail === 'string' && /\s/.test(detail) && /[a-z]/i.test(detail))
    return detail
  return "Sharing couldn't be saved. Try again."
}

export const SHARE_CHANGED =
  'Sharing changed in the meantime, so nothing was saved. The list shows what is saved now with your changes kept. Check it and save again.'
export const SAVE_UNCONFIRMED =
  "We couldn't confirm whether this was saved. The list shows what is saved now with your other changes kept. Check it and save again."
export const RELOAD_FAILED =
  "We couldn't load what is saved now. Close Share, open it again and check who has access."

export function sharingSaveError(status: number, detail: unknown, agent: boolean): string {
  if (status === 401) return statusMessage(status)
  if (detail === 'share_changed_since') return SHARE_CHANGED
  return agent
    ? friendlySaveError(status, detail)
    : (peopleSaveError(detail) ?? "Sharing couldn't be saved. Try again.")
}

const APPROVAL_ERRORS: Record<string, string> = {
  data_tables_changed:
    'What this artifact reads changed while you decided, so nothing was saved. Look at the tables again, then allow the data.',
  data_tables_unknown:
    'The tables this artifact reads could not be worked out, so nothing was saved. Check that its queries work.',
  approval_without_access:
    'The data can be allowed only to a person the artifact is shared with directly. Nothing was saved.',
  approval_not_needed:
    'The service account may already serve this person, so there is nothing to allow. Nothing was saved.',
}

export function approvalSaveError(detail: unknown): string | undefined {
  const error = (detail as { error?: unknown } | null | undefined)?.error
  return typeof error === 'string' ? APPROVAL_ERRORS[error] : undefined
}

function peopleSaveError(detail: unknown): string | null {
  if (!detail || typeof detail !== 'object') return null
  const { error, email, message, hint } = detail as {
    error?: unknown
    email?: unknown
    message?: unknown
    hint?: unknown
  }
  const refused = approvalSaveError(detail)
  if (refused) return refused
  if (error === 'audience_exceeded') return audienceExceededMessage({ message, hint })
  if (typeof error === 'string' && END_ERRORS.includes(error)) return endErrorMessage(error)
  if (error === 'service_app_share_admin_only')
    return typeof message === 'string' && message
      ? message
      : 'Only an admin shares an app that runs as a service account. Ask an admin to share it.'
  if (error === 'group_not_shareable')
    return 'You can change access only for groups you are in. Ask an admin for the others.'
  if (error !== 'unknown_user') return null
  return typeof email === 'string' && email
    ? `No Agnes account for ${email}.`
    : 'No Agnes account for that person.'
}

export function savedToast(
  opts: OpenRequest,
  queued: boolean,
  state: ShareState,
  added: string[],
  removed: string[],
  withdrawn: string[],
  nameOf: (id: string) => string,
): string {
  if (opts.resourceType !== 'agent' && !opts.usable) {
    if (queued) return `Share requested. ${SHARING_PENDING}.`
    if (withdrawn.length && !added.length && !removed.length)
      return pluralWord(withdrawn.length, 'Share request withdrawn', 'Share requests withdrawn')
    return state.visibility === 'private' && !state.users?.length
      ? 'Sharing turned off'
      : 'Sharing updated'
  }
  if (queued) {
    const queuedIds = state.pending_group_ids?.length
      ? state.pending_group_ids.filter((g) => added.includes(g))
      : added
    let qn = queuedIds.map(nameOf)
    if (qn.length > 2) qn = [`${qn.length} groups`]
    return qn.length
      ? `Request sent for ${joinNames(qn)}. You'll be notified.`
      : "Request sent. You'll be notified."
  }
  if (added.length && !removed.length)
    return added.length === 1
      ? `${nameOf(added[0] ?? '')} can use it now.`
      : `Shared with ${added.length} more groups.`
  if (removed.length && !added.length) {
    if (state.visibility === 'private') return 'Only you can use it now.'
    return removed.length === 1
      ? `${nameOf(removed[0] ?? '')} can no longer use it.`
      : `${removed.length} groups can no longer use it.`
  }
  if (withdrawn.length && !added.length && !removed.length)
    return pluralWord(withdrawn.length, 'Request withdrawn.', 'Requests withdrawn.')
  return 'Sharing updated.'
}
