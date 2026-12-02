import type { ArtifactDetail, ArtifactDetailApi, PageContext, ShareState, ShareTarget } from './api'
import { reachOf, serverMessage, type Reach } from './access'
import { sharingTooltip } from '../../patterns/sharing'
import { approvalSaveError, ownerWord, SHARE_CHANGED, type ShareOwner } from '../share-dialog/model'
import type { DataApprovalWrite } from '../data-approvals/AllowData'
import type { CheckBody, PersonOutcome } from '../share-dialog/outcome'
import {
  endChange,
  endErrorCode,
  endErrorMessage,
  endText,
  endedText,
  extendsEnd,
  hasEnded,
  sameEnd,
  type EndChange,
} from './accessEnds'

export type SharingRole = 'read' | 'contribute' | 'manage'
export type PasswordMode = 'keep' | 'set' | 'remove'
export interface SharingGrant {
  key: string
  kind: 'person' | 'group'
  id: string
  name: string
  email?: string
  level: SharingRole
  isEveryone: boolean
  locked: boolean
  foreign: boolean
  removed: boolean
  maxRole?: SharingRole
  endsAt?: string | null
}
export interface SharingDraft {
  audience: Reach
  grants: SharingGrant[]
  passwordMode: PasswordMode
  password: string
  hasPassword: boolean
  publicEndsAt?: string | null
  everyoneEndsAt?: string | null
}
export interface SharingSnapshot {
  artifact: ArtifactDetail
  context: PageContext
  state: ShareState
  groups: ShareTarget[]
}
const role = (value?: string): SharingRole =>
  value === 'manage' || value === 'editor'
    ? 'manage'
    : value === 'contribute' || value === 'commenter'
      ? 'contribute'
      : 'read'
export const roleRank = (value: SharingRole): number =>
  ({ read: 0, contribute: 1, manage: 2 })[value]
export function sharingDraft(snapshot: SharingSnapshot): SharingDraft {
  const { artifact, context, state, groups } = snapshot
  const ids = new Set([
    ...(state.group_ids ?? []),
    ...Object.keys(state.levels ?? {}),
    ...(state.locked_groups ?? []).map((g) => g.group_id),
  ])
  return {
    audience:
      artifact.visibility === 'public' && !context.public_links
        ? 'private'
        : reachOf(artifact, context.public_links),
    passwordMode: 'keep',
    password: '',
    hasPassword: Boolean(artifact.has_password),
    publicEndsAt: artifact.public_link_ends_at ?? null,
    everyoneEndsAt: state.group_ends?.everyone?.ends_at ?? artifact.everyone_ends_at ?? null,
    grants: [
      ...[...ids].map((id): SharingGrant => {
        const target = groups.find((g) => g.id === id)
        const known = context.shared_groups?.find((g) => g.id === id)
        const locked = state.locked_groups?.find((g) => g.group_id === id)
        return {
          key: `group:${id}`,
          kind: 'group',
          id,
          name: known?.name ?? target?.name ?? locked?.name ?? id,
          level: role(state.levels?.[id] ?? known?.level),
          isEveryone: id === 'everyone' || Boolean(known?.is_everyone ?? target?.is_everyone),
          locked: false,
          maxRole: !target ? role(state.levels?.[id] ?? known?.level) : undefined,
          foreign: !target,
          removed: false,
          endsAt: id === 'everyone' ? undefined : (state.group_ends?.[id]?.ends_at ?? null),
        }
      }),
      ...(state.users ?? []).map((user): SharingGrant => ({
        key: `person:${user.user_id}`,
        kind: 'person',
        id: user.user_id,
        name: user.name || user.email || 'Unavailable account',
        email: user.email ?? undefined,
        level: role(user.level),
        isEveryone: false,
        locked: !user.email,
        foreign: false,
        removed: false,
        endsAt: user.ends_at ?? null,
      })),
    ],
  }
}
const endKey = (value: string | null | undefined): number | null =>
  value ? Date.parse(value) : null
export const grantsKey = (draft: SharingDraft): string =>
  JSON.stringify(
    draft.grants
      .filter((g) => !g.removed)
      .map((g): [string, SharingRole, number | null] => [
        g.key,
        g.level,
        g.isEveryone ? null : endKey(g.endsAt),
      ])
      .sort((a, b) => a[0].localeCompare(b[0])),
  )
export const FOREIGN_END_REASON =
  'Only a group you can share with can get a later end date or no end date.'
export const grantEnd = (draft: SharingDraft, grant: SharingGrant): string | null | undefined =>
  grant.isEveryone ? draft.everyoneEndsAt : grant.endsAt
export function foreignEndLimit(
  saved: SharingDraft | null | undefined,
  grant: SharingGrant,
): string | undefined {
  if (!grant.foreign || !saved) return undefined
  const held = saved.grants.find((g) => g.key === grant.key)
  return (held && grantEnd(saved, held)) || undefined
}
export const hasEveryoneGrant = (draft: SharingDraft): boolean =>
  draft.grants.some((g) => g.isEveryone && !g.removed)
const publicEndChange = (draft: SharingDraft, saved: SharingDraft): EndChange =>
  draft.audience === 'public' ? endChange(saved.publicEndsAt, draft.publicEndsAt) : undefined
const everyoneEndChange = (draft: SharingDraft, saved: SharingDraft): EndChange =>
  draft.audience === 'everyone' || hasEveryoneGrant(draft)
    ? endChange(saved.everyoneEndsAt, draft.everyoneEndsAt)
    : undefined
export const linkUnsaved = (draft: SharingDraft, saved: SharingDraft): boolean =>
  draft.audience !== saved.audience ||
  publicEndChange(draft, saved) !== undefined ||
  everyoneEndChange(draft, saved) !== undefined ||
  (draft.audience === 'public' && draft.passwordMode !== 'keep')
export const sharingDirty = (draft: SharingDraft, saved: SharingDraft): boolean =>
  grantsKey(draft) !== grantsKey(saved) || linkUnsaved(draft, saved)
export function endSummary(instant: string | null | undefined): string {
  if (!instant) return ''
  return Date.parse(instant) <= Date.now() ? endedText(instant) : `Access ends ${endText(instant)}`
}
const ROLE_WORD: Record<SharingRole, string> = {
  read: 'Reader',
  contribute: 'Commenter',
  manage: 'Editor',
}
export function grantChanges(
  saved: SharingDraft | null | undefined,
  draft: SharingDraft,
): string[] {
  return draft.grants
    .filter((g) => !g.removed)
    .flatMap((g) => {
      const held = saved?.grants.find((item) => item.key === g.key)
      const was = held && saved ? grantEnd(saved, held) : undefined
      const ends = grantEnd(draft, g)
      if (held && held.level === g.level && sameEnd(was, ends)) return []
      const end = ends ? ` · ${endSummary(ends)}` : was ? ' · No end date' : ''
      return [`${g.name}: ${ROLE_WORD[g.level]}${end}`]
    })
}
export function audienceEndChanges(
  saved: SharingDraft | null | undefined,
  draft: SharingDraft,
): string[] {
  const [label, was, ends] =
    draft.audience === 'public'
      ? ['Public link', saved?.publicEndsAt, draft.publicEndsAt]
      : draft.audience === 'everyone' && !hasEveryoneGrant(draft)
        ? ['Everyone', saved?.everyoneEndsAt, draft.everyoneEndsAt]
        : [null, null, null]
  if (!label || sameEnd(was, ends)) return []
  return [`${label}: ${ends ? endSummary(ends) : 'No end date'}`]
}
const inEffect = (draft: SharingDraft, grant: SharingGrant): boolean =>
  !grant.removed && !hasEnded(grantEnd(draft, grant))
export function sharingSummary(
  draft: SharingDraft,
  brand = 'this instance',
  owner?: ShareOwner | null,
): string {
  const live = draft.grants.filter((g) => inEffect(draft, g))
  const broad = live.some((g) => g.isEveryone)
  const publicLive = draft.audience === 'public' && !hasEnded(draft.publicEndsAt)
  const everyoneLive = draft.audience === 'everyone' && !hasEnded(draft.everyoneEndsAt)
  const audience = publicLive
    ? sharingTooltip('public', { instanceName: brand }).replace(/\.$/, '')
    : everyoneLive || broad
      ? sharingTooltip('everyone', { instanceName: brand }).replace(/\.$/, '')
      : live.length > 0
        ? `${ownerWord(owner)} and the listed people and groups`
        : sharingTooltip('private', { instanceName: brand }).replace(/\.$/, '')
  const ends = publicLive
    ? endSummary(draft.publicEndsAt)
    : everyoneLive
      ? endSummary(draft.everyoneEndsAt)
      : ''
  const password =
    publicLive &&
    (draft.passwordMode === 'set' || (draft.passwordMode === 'keep' && draft.hasPassword))
  return `${audience}${ends ? ` · ${ends}` : ''}${password ? ' · password required' : ''}${draft.audience === 'private' && broad ? ' (Everyone group still has access)' : ''}`
}
export const snapshotKey = (snapshot: SharingSnapshot): string =>
  JSON.stringify([
    grantsKey(sharingDraft(snapshot)),
    endKey(sharingDraft(snapshot).publicEndsAt),
    endKey(sharingDraft(snapshot).everyoneEndsAt),
    snapshot.artifact.visibility,
    snapshot.artifact.instance_audience,
    snapshot.artifact.password_epoch,
    snapshot.artifact.has_password,
    snapshot.artifact.share_generation,
    snapshot.context.public_links,
    snapshot.context.is_owner,
    snapshot.context.is_page_admin,
  ])
export async function readSharing(client: ArtifactDetailApi, id: string): Promise<SharingSnapshot> {
  const [artifact, context, state, groups] = await Promise.all([
    client.detail(id),
    client.context(id),
    client.shareState(id),
    client.shareGroups(),
  ])
  return { artifact, context, state, groups }
}
type EndStage = 'audience' | 'sharing' | 'everyone' | 'public'
const changedSince = (error: unknown): boolean =>
  (error as { detail?: unknown } | null)?.detail === 'share_changed_since'
export class SharingConflict extends Error {}
export interface EndFieldProblem {
  key: string | null
  message: string
}
export class SharingSaveFailure extends Error {
  constructor(
    error: unknown,
    readonly committedAudience: Reach | undefined,
    readonly endField?: EndFieldProblem,
    readonly outcomes: PersonOutcome[] = [],
  ) {
    super(
      (changedSince(error) ? SHARE_CHANGED : undefined) ??
        approvalSaveError((error as { detail?: unknown } | null)?.detail) ??
        endField?.message ??
        (error instanceof Error ? serverMessage(error) : 'Could not save sharing.'),
    )
  }
}
export interface SharingSaved extends SharingSnapshot {
  outcomes: PersonOutcome[]
}
const targetKey = (error: unknown): string | null => {
  const detail = (error as { detail?: unknown } | null)?.detail
  if (!detail || typeof detail !== 'object') return null
  const { target_kind: kind, target_id: id } = detail as {
    target_kind?: unknown
    target_id?: unknown
  }
  if (kind === 'public_link') return 'public'
  if (kind === 'everyone') return 'everyone'
  if (kind === 'group' && typeof id === 'string')
    return id === 'everyone' ? 'everyone' : `group:${id}`
  if (kind === 'user' && typeof id === 'string') return `person:${id}`
  return null
}
function endProblem(error: unknown, candidates: string[]): EndFieldProblem | undefined {
  const code = endErrorCode(error)
  if (!code) return undefined
  const named = targetKey(error)
  return {
    key: named ?? (candidates.length === 1 ? candidates[0]! : null),
    message: endErrorMessage(code),
  }
}
const grantState = (state: ShareState, everyoneEnd: boolean): string =>
  JSON.stringify([
    Object.entries(state.group_ends ?? {})
      .filter(([id]) => everyoneEnd || id !== 'everyone')
      .map(([id, end]) => [id, endKey(end.ends_at)])
      .sort(),
    [...(state.group_ids ?? [])].sort(),
    Object.entries(state.levels ?? {}).sort(),
    (state.users ?? []).map((u) => [u.user_id, u.level, u.ends_at ?? null]).sort(),
  ])

export function grantsBody(previous: SharingDraft, draft: SharingDraft, everyPerson = false) {
  const active = draft.grants.filter((g) => !g.removed)
  const groups = active.filter((g) => g.kind === 'group')
  const held = new Map(previous.grants.map((g) => [g.key, g]))
  const personEnds = new Map<string, EndChange>()
  const groupEnds: Record<string, string | null> = {}
  for (const g of active) {
    const change = endChange(held.get(g.key)?.endsAt, g.endsAt)
    if (g.kind === 'person') personEnds.set(g.key, change)
    else if (!g.isEveryone && change !== undefined) groupEnds[g.id] = change
  }
  const everyoneEnd = everyoneEndChange(draft, previous)
  if (draft.audience !== 'everyone' && everyoneEnd !== undefined && hasEveryoneGrant(draft))
    groupEnds.everyone = everyoneEnd
  const roles = (grants: SharingGrant[]) =>
    JSON.stringify(
      grants
        .filter((g) => g.kind === 'person')
        .map((g): [string, SharingRole] => [g.key, g.level])
        .sort(),
    )
  const peopleChanged =
    everyPerson ||
    roles(previous.grants) !== roles(active) ||
    [...personEnds.values()].some((change) => change !== undefined)
  const endKeys = [
    ...[...personEnds].filter(([, change]) => change !== undefined).map(([key]) => key),
    ...Object.keys(groupEnds).map((id) => (id === 'everyone' ? 'everyone' : `group:${id}`)),
  ]
  return {
    peopleChanged,
    endKeys,
    changed: grantsKey(previous) !== grantsKey(draft) || endKeys.length > 0,
    body: {
      group_ids: groups.map((g) => g.id),
      levels: Object.fromEntries(groups.map((g) => [g.id, g.level])),
      remove_group_ids: previous.grants
        .filter((g) => g.kind === 'group' && !groups.some((wanted) => wanted.id === g.id))
        .map((g) => g.id),
      ...(peopleChanged
        ? {
            users: active
              .filter((g) => g.kind === 'person')
              .map((g) => {
                const change = personEnds.get(g.key)
                return {
                  email: g.email ?? '',
                  level: g.level,
                  ...(change !== undefined ? { ends_at: change } : {}),
                }
              }),
          }
        : {}),
      ...(Object.keys(groupEnds).length > 0 ? { group_ends_at: groupEnds } : {}),
    },
  }
}

export function sharingCheckBody(saved: SharingDraft, draft: SharingDraft): CheckBody {
  const { body, changed } = grantsBody(saved, draft)
  return changed ? body : {}
}

export function draftWithoutSkipped(
  saved: SharingDraft,
  draft: SharingDraft,
  skipped: ReadonlySet<string>,
): SharingDraft {
  if (skipped.size === 0) return draft
  return {
    ...draft,
    grants: draft.grants.flatMap((g) =>
      g.kind === 'person' && skipped.has(g.id)
        ? saved.grants.filter((held) => held.key === g.key)
        : [g],
    ),
  }
}

export async function saveSharing(
  client: ArtifactDetailApi,
  baseline: SharingSnapshot,
  draft: SharingDraft,
  approval?: DataApprovalWrite,
): Promise<SharingSaved> {
  const id = baseline.artifact.id
  const fresh = await readSharing(client, id)
  if (snapshotKey(fresh) !== snapshotKey(baseline))
    throw new SharingConflict(
      'Sharing changed elsewhere. Your draft is preserved. Cancel to load current access before editing again.',
    )
  if (
    (fresh.context.level !== 'owner' && fresh.context.level !== 'admin') ||
    fresh.artifact.trashed_at
  )
    throw new Error('You no longer have permission to change sharing.')
  if (draft.audience === 'public' && !fresh.context.public_links)
    throw new Error('Public links are turned off on this instance.')
  if (draft.audience === 'public' && draft.passwordMode === 'set' && !draft.password.trim())
    throw new Error('Enter a password before saving.')
  const previous = sharingDraft(fresh)
  for (const held of previous.grants) {
    const wanted = draft.grants.find((g) => g.key === held.key && !g.removed)
    if (held.locked && (!wanted || wanted.level !== held.level))
      throw new Error('A locked grant must be preserved.')
    if (held.foreign && wanted && roleRank(wanted.level) > roleRank(held.level))
      throw new Error('Only an admin can raise this group’s role.')
    if (
      held.foreign &&
      wanted &&
      !(held.isEveryone && draft.audience === 'everyone') &&
      extendsEnd(grantEnd(previous, held), grantEnd(draft, wanted))
    )
      throw new Error(FOREIGN_END_REASON)
  }
  const {
    body: grants,
    changed: grantsTouched,
    peopleChanged,
    endKeys,
  } = grantsBody(previous, draft, Boolean(approval))
  const publicEnd = publicEndChange(draft, previous)
  const everyoneEnd = everyoneEndChange(draft, previous)
  const grantToAudience =
    draft.audience === 'everyone' &&
    previous.audience !== 'everyone' &&
    hasEveryoneGrant(previous) &&
    !hasEveryoneGrant(draft)
  const audienceToGrant =
    draft.audience === 'private' && previous.audience === 'everyone' && hasEveryoneGrant(draft)
  let everyoneDone = false
  const setEveryoneAudience = async () => {
    stage = 'everyone'
    const audienceChanged =
      fresh.artifact.instance_audience !== 'everyone' || committedAudience === 'private'
    if (audienceChanged || everyoneEnd !== undefined)
      await client.updateSettings(id, {
        ...(audienceChanged ? { instance_audience: 'everyone' as const } : {}),
        ...(everyoneEnd !== undefined ? { everyone_ends_at: everyoneEnd } : {}),
      })
    everyoneDone = true
  }
  if (peopleChanged && previous.grants.some((g) => g.kind === 'person' && !g.email))
    throw new Error(
      'An existing account cannot be resolved. People access cannot safely be replaced.',
    )
  let committedAudience: Reach | undefined
  let stage = 'audience' as EndStage
  let outcomes: PersonOutcome[] = []
  let touched = false
  try {
    if (draft.audience !== 'public' && previous.audience !== draft.audience && !audienceToGrant) {
      stage = 'audience'
      touched = true
      if (draft.audience === 'private' || fresh.artifact.visibility === 'public') {
        await client.updateSettings(id, { instance_audience: 'shared' })
        if (fresh.artifact.visibility !== 'public') committedAudience = 'private'
      }
      if (fresh.artifact.visibility === 'public') {
        await client.setVisibility(id, 'instance')
        committedAudience = 'private'
      }
    }
    if (
      draft.audience === 'public' &&
      draft.passwordMode === 'set' &&
      fresh.artifact.visibility === 'public'
    ) {
      touched = true
      await client.setPassword(id, draft.password)
    }
    if (grantToAudience) {
      touched = true
      await setEveryoneAudience()
    }
    if (grantsTouched || approval) {
      stage = 'sharing'
      const current = touched ? await client.shareState(id) : fresh.state
      const sendsEveryoneEnd = grants.group_ends_at?.everyone !== undefined
      if (
        touched &&
        grantState(current, sendsEveryoneEnd) !== grantState(fresh.state, sendsEveryoneEnd)
      )
        throw new SharingConflict(SHARE_CHANGED)
      const generation = touched
        ? current.share_generation
        : (current.share_generation ?? fresh.artifact.share_generation)
      const saved = await client.setSharing(id, {
        ...grants,
        ...approval,
        skip_uncovered: true,
        ...(generation != null ? { expected_share_generation: generation } : {}),
        confirm_broad_share: false,
      })
      outcomes = saved?.outcomes ?? []
    }
    if (audienceToGrant) {
      stage = 'audience'
      await client.updateSettings(id, { instance_audience: 'shared' })
      committedAudience = 'private'
    }
    if (draft.audience === 'everyone' && !everyoneDone) await setEveryoneAudience()
    if (
      draft.audience === 'public' &&
      (fresh.artifact.visibility !== 'public' || publicEnd !== undefined)
    ) {
      stage = 'public'
      await client.setVisibility(
        id,
        'public',
        fresh.artifact.visibility !== 'public' && draft.passwordMode === 'set'
          ? draft.password
          : undefined,
        publicEnd,
      )
    }
    if (
      draft.audience === 'public' &&
      draft.passwordMode === 'remove' &&
      fresh.artifact.has_password
    )
      await client.clearPassword(id)
    return { ...(await readSharing(client, id)), outcomes }
  } catch (error) {
    const candidates =
      stage === 'sharing'
        ? endKeys
        : stage === 'everyone'
          ? ['everyone']
          : stage === 'public'
            ? ['public']
            : []
    throw new SharingSaveFailure(error, committedAudience, endProblem(error, candidates), outcomes)
  }
}

export function reconcileSharing(
  before: SharingDraft,
  wanted: SharingDraft,
  current: SharingDraft,
  committedAudience?: Reach,
): SharingDraft {
  const grants = [...current.grants]
  for (const next of wanted.grants) {
    const old = before.grants.find((g) => g.key === next.key)
    const actual = current.grants.find((g) => g.key === next.key)
    const value = (grant: SharingGrant | undefined) =>
      grant && !grant.removed ? `${grant.level}|${endKey(grant.endsAt) ?? ''}` : null
    if (value(old) === value(next)) continue
    if (value(actual) !== value(old) && value(actual) !== value(next))
      throw new SharingConflict(
        'A recipient’s access changed elsewhere. Your draft is preserved. Cancel to load current access before editing again.',
      )
    const index = grants.findIndex((g) => g.key === next.key)
    if (index < 0) grants.push(next)
    else grants[index] = next
  }
  const audience = wanted.audience === before.audience ? current.audience : wanted.audience
  if (
    wanted.audience !== before.audience &&
    current.audience !== before.audience &&
    current.audience !== wanted.audience &&
    current.audience !== committedAudience
  ) {
    throw new SharingConflict(
      'The audience changed while saving. Your draft is preserved. Cancel to load current access before editing again.',
    )
  }
  const reconcileEnd = (
    was: string | null | undefined,
    wants: string | null | undefined,
    now: string | null | undefined,
  ) => {
    if (sameEnd(was, wants)) return now
    if (sameEnd(now, was) || sameEnd(now, wants)) return wants
    throw new SharingConflict(
      'An access end date changed elsewhere. Your draft is preserved. Cancel to load current access before editing again.',
    )
  }
  return {
    ...wanted,
    audience,
    grants,
    publicEndsAt: reconcileEnd(before.publicEndsAt, wanted.publicEndsAt, current.publicEndsAt),
    everyoneEndsAt: reconcileEnd(
      before.everyoneEndsAt,
      wanted.everyoneEndsAt,
      current.everyoneEndsAt,
    ),
  }
}
