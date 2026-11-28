import type { components } from '../../api/schema'
import { pluralize } from '../../patterns/pluralize'
import {
  desiredGroupIds,
  groupEndsBody,
  groupsDirty,
  joinNames,
  LEVELS,
  peopleBody,
  type Model,
} from './model'

export type ShareOutcome = components['schemas']['ShareOutcomeResponse']
export type PersonOutcome = components['schemas']['SharePersonOutcome']
export type DataBlocker = components['schemas']['ShareDataBlocker']

export type CheckBody = components['schemas']['ShareOutcomeRequest']

export const CHECKING = 'Checking live data access…'
export const APPROVAL_STEP =
  "An admin can allow them the data in Share, where that is turned on, or add them to a group the live data's service account may serve."

export interface OutcomeLine {
  text: string
  attention: boolean
  until?: string
  action?: { label: string; description: string; onClick: () => void }
}

export interface LeftOut {
  key: string
  name: string
  role: string | null
}

function roleName(level: string | null | undefined): string {
  return LEVELS.find(([value]) => value === level)?.[1] ?? 'Reader'
}

export function outcomeLine(outcome: PersonOutcome, isNew: boolean): OutcomeLine | null {
  switch (outcome.data) {
    case 'will_see_data':
      if (outcome.approved_by)
        return {
          text: `Data allowed by ${outcome.approved_by}`,
          ...(outcome.approved_until ? { until: outcome.approved_until } : {}),
          attention: false,
        }
      return isNew ? { text: 'Will see the data', attention: false } : null
    case 'needs_data_approval':
      return {
        text:
          outcome.disposition === 'skip' && outcome.effective_level
            ? `Needs data approval · stays ${roleName(outcome.effective_level)}`
            : 'Needs data approval',
        attention: true,
      }
    case 'not_possible':
      return {
        text: outcome.user_id
          ? 'Cannot open it: this account is deactivated'
          : 'Cannot be added: no active account with this email. Remove them to save.',
        attention: true,
      }
    default:
      return null
  }
}

function blockerName(blocker: DataBlocker): string {
  if (blocker.kind === 'everyone') return 'Everyone'
  if (blocker.kind === 'public_link') return 'the public link'
  if (blocker.kind === 'owner') return 'the owner'
  return blocker.name || (blocker.kind === 'group' ? 'a group' : 'a person with access')
}

export function blockersText(blockers: readonly DataBlocker[], refused = false): string | null {
  if (blockers.length === 0) return null
  if (blockers.some((b) => b.kind === 'account'))
    return 'Nobody can see the live data now: the service account that fetches it is not available. Ask an admin to check it.'
  const names = [...new Set(blockers.map(blockerName))]
  const shown = names.length > 4 ? [...names.slice(0, 3), `${names.length - 3} more`] : names
  if (refused)
    return `The service account that fetches the live data may not serve ${joinNames(shown)}, so this cannot be saved. Remove that access, or ask an admin to let the account serve it.`
  return `The live data is blocked for everyone, because its service account may not serve ${joinNames(shown)}. Remove that access, or ask an admin to let the account serve it.`
}

export function personOutcomes(
  outcome: ShareOutcome | undefined,
): (person: { id: string; email?: string | null }) => PersonOutcome | undefined {
  const people = outcome?.people ?? []
  const byId = new Map(people.filter((p) => p.user_id).map((p) => [p.user_id, p]))
  const byEmail = new Map(people.map((p) => [(p.email ?? '').trim().toLowerCase(), p]))
  return (person) =>
    byId.get(person.id) ??
    (person.email ? byEmail.get(person.email.trim().toLowerCase()) : undefined)
}

export function waitingForData(
  outcome: ShareOutcome | undefined,
  open: (userId: string) => boolean,
): { ids: string[]; tables: NonNullable<ShareOutcome['data_tables']> } | null {
  if (!outcome?.data_tables) return null
  const ids = outcome.people?.flatMap((p) =>
    p.data === 'needs_data_approval' && p.user_id && open(p.user_id) ? [p.user_id] : [],
  )
  return ids?.length ? { ids, tables: outcome.data_tables } : null
}

export function checkBody(m: Model): CheckBody {
  return shareBody(m, false)
}

export function shareBody(m: Model, groupsAlways = true) {
  const ids = desiredGroupIds(m)
  const users = m.editPeople ? peopleBody(m) : null
  const groupEnds = groupEndsBody(m)
  const sendGroups = groupsDirty(m) || (groupsAlways && !users)
  const levels =
    m.levelOptions.length > 0
      ? Object.fromEntries(
          ids
            .filter((g) => (m.levels[g] || 'read') !== 'read')
            .map((g) => [g, m.levels[g] ?? 'read']),
        )
      : undefined
  return {
    ...(sendGroups ? { group_ids: ids } : {}),
    ...(sendGroups && levels ? { levels } : {}),
    ...(users ? { users } : {}),
    ...(groupEnds ? { group_ends_at: groupEnds } : {}),
  }
}

export function skippedIds(outcome: ShareOutcome | undefined): Set<string> {
  return new Set(
    (outcome?.people ?? []).flatMap((p) =>
      p.disposition === 'skip' && p.user_id ? [p.user_id] : [],
    ),
  )
}

export function withoutSkipped(m: Model, outcome: ShareOutcome | undefined): Model {
  const skipped = skippedIds(outcome)
  if (skipped.size === 0) return m
  return {
    ...m,
    people: m.people.flatMap((p) =>
      skipped.has(p.id) ? m.peopleAtOpen.filter((held) => held.id === p.id) : [p],
    ),
  }
}

export function leftOutText(outcome: ShareOutcome | undefined): string {
  const count = skippedIds(outcome).size
  return count
    ? `${pluralize(count, 'person needs', 'people need')} data approval and will be left out.`
    : ''
}

export function saveRefusal(
  check: { fresh: boolean; data: ShareOutcome | undefined },
  { changes, refusalHolds = true }: { changes: boolean; refusalHolds?: boolean },
): string | undefined {
  if (!check.fresh || !check.data) return undefined
  if (check.data.refused === 'unknown_user')
    return 'Remove the people who cannot be added, then save.'
  if (check.data.refused && refusalHolds)
    return blockersText(check.data.blockers ?? [], true) ?? 'This sharing cannot be saved.'
  if (!changes && skippedIds(check.data).size > 0)
    return 'Everyone changed here needs data approval, so there is nothing to save yet.'
  return undefined
}

export const NOT_SAVEABLE = 'This cannot be saved yet.'

export function savePreview({
  refused,
  changes,
  text,
  left,
  separator = ' ',
}: {
  refused: boolean
  changes: boolean
  text: string
  left: string
  separator?: string
}): string {
  if (refused) return NOT_SAVEABLE
  return [left && !changes ? 'Nothing will be saved yet.' : text, left]
    .filter(Boolean)
    .join(changes ? separator : ' ')
}

export function leftOutOf(
  outcomes: readonly PersonOutcome[] | null | undefined,
  nameOf: (userId: string) => string,
): LeftOut[] {
  return (outcomes ?? [])
    .filter((o) => o.disposition === 'skip')
    .map((o) => ({
      key: o.user_id ?? o.email ?? '',
      name: o.user_id ? nameOf(o.user_id) : (o.email ?? 'A person'),
      role: o.effective_level ? roleName(o.effective_level) : null,
    }))
}

export const allowedText = (count: number): string =>
  `Data allowed for ${pluralize(count, 'person', 'people')}.`

export function partialToast(left: readonly LeftOut[], saved: boolean): string {
  const added = left.filter((p) => p.role === null).length
  const kept = left.length - added
  const parts = [
    ...(added ? [`${pluralize(added, 'person was', 'people were')} not added`] : []),
    ...(kept ? [`${pluralize(kept, 'person keeps', 'people keep')} the access they had`] : []),
  ]
  return `${saved ? 'Access saved in part' : 'Nothing was saved'}: ${joinNames(parts)}.`
}
