/* What the Share dialog shows and what Save will write, as plain data.
 *
 * The dialog is a search to ADD a group, then "Who can use it": only the
 * groups that have it, are waiting for approval, were declined, are about to
 * be added, or that the caller can't change. Nothing changes until Save, and
 * the footer says what Save will do. Kept free of React so the rules are
 * tested on their own. The legacy fallback (app/web/static/js/components/
 * share_dialog.js) implements the same rules for pages whose island bundle is
 * missing. */

export type ShareLevel = 'read' | 'contribute' | 'manage'

export interface ShareGroup {
  id: string
  name: string
  is_everyone: boolean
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
  users?: unknown[] | null
  audience?: string | null
  visibility?: string
}

export interface OpenRequest {
  resourceType: string
  resourceId: string
  title?: string
  note?: string
  approvalRequired?: boolean
  draft?: boolean
  isAdmin?: boolean
}

export interface Model {
  agent: boolean
  approval: boolean
  artifact: boolean
  groups: ShareGroup[]
  granted: string[]
  pending: string[]
  declined: DeclinedShare[]
  locked: { id: string; name: string }[]
  levelsAtOpen: Record<string, string>
  people: number
  audience: string | null
  removed: Record<string, true>
  added: string[]
  levels: Record<string, string>
}

export const EVERYONE = 'everyone'
export const LEVELS: [ShareLevel, string][] = [
  ['read', 'Reader'],
  ['contribute', 'Commenter'],
  ['manage', 'Editor'],
]

export function newModel(opts: OpenRequest, groups: ShareGroup[], state: ShareState): Model {
  const shareable = new Set(groups.map((g) => g.id))
  const locked = (state.locked_groups ?? []).map((lg) => ({ id: lg.group_id, name: lg.name }))
  const lockedIds = new Set(locked.map((l) => l.id))
  const onlyShareable = (ids: string[] | undefined) =>
    (ids ?? []).filter((g) => shareable.has(g) && !lockedIds.has(g))
  const agent = opts.resourceType === 'agent'
  const artifact = opts.resourceType === 'artifact'
  return {
    agent,
    approval: !!opts.approvalRequired,
    artifact,
    groups,
    granted: onlyShareable(state.group_ids),
    pending: onlyShareable(state.pending_group_ids),
    declined: agent ? [...(state.declined ?? [])] : [],
    locked,
    levelsAtOpen: { ...(state.levels ?? {}) },
    // Artifacts can also be shared with people one by one; while any are,
    // the item is never "only you", whatever the groups say.
    people: (state.users ?? []).length,
    // An artifact's own audience setting reaches people without any group
    // grant; it is shown, not edited, here.
    audience: artifact ? (state.audience ?? null) : null,
    removed: {},
    added: [],
    levels: { ...(state.levels ?? {}) },
  }
}

export function groupName(m: Model, id: string): string | null {
  const g = m.groups.find((x) => x.id === id)
  if (!g) return null
  return g.is_everyone ? 'Everyone' : g.name
}

export function isEveryoneId(m: Model, id: string): boolean {
  return id === EVERYONE || !!m.groups.find((g) => g.id === id)?.is_everyone
}

export type Tone = 'neutral' | 'info' | 'warn' | 'danger'
export type Act = 'remove' | 'undo-remove' | 'undo-add' | 'ask' | 'dismiss'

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

/* The rows of "Who can use it", newest intent first: groups about to be
   added, then waiting, declined, those that have it, and the ones the caller
   can't change. Each row says its state in words, not colour alone, and
   lists only the actions that make sense for it. */
export function buildRows(m: Model, fmtDate: (iso: string) => string = (iso) => iso): Row[] {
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
        status: again ? 'Will ask again' : m.approval ? 'Will ask' : 'Will get access',
        tone: 'info',
        meta: m.approval
          ? everyone
            ? 'Every account, now and later · an admin takes a closer look at this one'
            : 'An admin reviews it after you save'
          : everyone
            ? 'Every account, including people who join later'
            : 'Gets access when you save',
        level: m.artifact && !everyone ? m.levels[id] || 'read' : null,
        // Asking again keeps the admin's reason in view: it is what the owner
        // is answering.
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
        status: gone ? 'Will be withdrawn' : 'Waiting for approval',
        tone: gone ? 'neutral' : 'warn',
        meta: gone ? 'The request is withdrawn when you save' : 'An admin reviews it',
        actions: [
          gone ? { act: 'undo-remove', label: 'Undo' } : { act: 'remove', label: 'Withdraw' },
        ],
      }),
    )
  }
  const hasIt = new Set([...m.granted, ...m.locked.map((l) => l.id)])
  for (const d of m.declined) {
    if (m.added.includes(d.group_id) || hasIt.has(d.group_id)) continue
    const who = d.decided_by_name ? `Declined by ${d.decided_by_name}` : 'Declined by an admin'
    rows.push(
      row({
        id: d.group_id,
        kind: 'declined',
        name: d.group_name || groupName(m, d.group_id) || 'A group',
        status: 'Declined',
        tone: 'danger',
        meta: who + (d.decided_at ? ` on ${fmtDate(d.decided_at)}` : ''),
        quote: d.note ? d.note.trim() : '',
        noReason: !d.note,
        // Asking again needs a group the owner can still share into.
        actions: [
          ...(groupName(m, d.group_id) ? [{ act: 'ask' as const, label: 'Ask again' }] : []),
          { act: 'dismiss' as const, label: 'Dismiss', quiet: true },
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
        level: m.artifact && !everyone && !gone ? m.levels[id] || 'read' : null,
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
}

export function changes(m: Model): Changes {
  const removedGranted = m.granted.filter((g) => m.removed[g])
  const withdrawn = m.pending.filter((g) => m.removed[g])
  const levelChanges = m.artifact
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
  }
}

export function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`
}

export function joinNames(list: string[]): string {
  if (list.length <= 1) return list.join('')
  return `${list.slice(0, -1).join(', ')} and ${list[list.length - 1]}`
}

/* The PUT body's groups: every shareable group that should end up with it or
   keep waiting. Locked groups are left out on purpose — the server preserves
   grants outside the caller's shareable set. */
export function desiredGroupIds(m: Model): string[] {
  const keep = (g: string) => !m.removed[g]
  return [...new Set([...m.granted.filter(keep), ...m.pending.filter(keep), ...m.added])]
}

export interface Summary {
  text: string
  dirty: boolean
  saveLabel: string
}

/* The footer sentence and the Save button's label, from the same counts. */
export function changeSummary(m: Model): Summary {
  const c = changes(m)
  const everyoneAdded = m.added.some((g) => isEveryoneId(m, g))
  const others = m.added.length - (everyoneAdded ? 1 : 0)
  const whom = [
    ...(everyoneAdded ? ['Everyone'] : []),
    ...(others ? [plural(others, 'group', 'groups')] : []),
  ].join(' and ')
  const parts: string[] = []
  if (c.asks) parts.push(`asks an admin about ${whom}`)
  if (c.gives) parts.push(`gives ${whom} access`)
  if (c.removes) parts.push(`removes ${plural(c.removes, 'group', 'groups')}`)
  if (c.withdraws) parts.push(`withdraws ${plural(c.withdraws, 'request', 'requests')}`)
  if (c.levels) parts.push(`changes access for ${plural(c.levels, 'group', 'groups')}`)
  const dirty = parts.length > 0
  let text = dirty ? `Saving ${joinNames(parts)}.` : 'No changes yet.'
  if (c.asks) text += " You'll get a notification when an admin decides."
  else if (c.removes && !desiredGroupIds(m).length && !m.locked.length && !m.people && !m.audience)
    text += m.agent ? ' Only you will be able to use it.' : ' Only you will see it.'
  return {
    text,
    dirty,
    saveLabel: c.asks ? (c.asks === 1 ? 'Send request' : `Send ${c.asks} requests`) : 'Save',
  }
}

/* The search: every shareable group not already listed, Everyone first. */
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
    .filter((g) => !listed.has(g.id) && (!q || g.name.toLowerCase().includes(q)))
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
  if (act === 'ask') return m.added.includes(id) ? m : { ...m, added: [...m.added, id] }
  return m
}

export function addGroup(m: Model, id: string): Model {
  return m.added.includes(id) ? m : { ...m, added: [...m.added, id] }
}

export function noteLines(opts: OpenRequest): { text: string; warn?: boolean }[] {
  if (opts.resourceType !== 'agent') return opts.note ? [{ text: opts.note }] : []
  // One short paragraph, read before choosing groups: what members get and
  // whose access the agent answers with.
  const lines: { text: string; warn?: boolean }[] = [
    {
      text:
        "Members can chat with it and see how it's set up, but not change it. It answers with your access, limited to what you attached." +
        (opts.approvalRequired ? ' Approval also covers later changes.' : ''),
    },
  ]
  if (opts.draft)
    lines.push({
      warn: true,
      text: 'This agent is still a draft. People you share it with will see it as a draft.',
    })
  return lines
}

/* Agents: a save error says what to do, never a raw code (SA-13). */
export function friendlySaveError(status: number, detail: unknown): string {
  const code =
    typeof detail === 'string'
      ? detail
      : detail &&
          typeof detail === 'object' &&
          typeof (detail as { error?: unknown }).error === 'string'
        ? (detail as { error: string }).error
        : ''
  if (code === 'group_not_shareable') return "You can only share with groups you're in."
  if (status === 403) return "You can't change sharing for this agent."
  if (status === 409 && typeof detail === 'string' && /\s/.test(detail) && /[a-z]/i.test(detail))
    return detail
  return "Sharing couldn't be saved. Try again."
}

/* The toast after a save names the outcome (SA-18). */
export function savedToast(
  opts: OpenRequest,
  queued: boolean,
  state: ShareState,
  added: string[],
  removed: string[],
  withdrawn: string[],
  nameOf: (id: string) => string,
): string {
  if (opts.resourceType !== 'agent') {
    if (queued) return 'Share requested — waiting for admin approval'
    if (withdrawn.length && !added.length && !removed.length)
      return withdrawn.length === 1 ? 'Share request withdrawn' : 'Share requests withdrawn'
    return state.visibility === 'private' ? 'Sharing turned off' : 'Sharing updated'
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
    return withdrawn.length === 1 ? 'Request withdrawn.' : 'Requests withdrawn.'
  return 'Sharing updated.'
}
