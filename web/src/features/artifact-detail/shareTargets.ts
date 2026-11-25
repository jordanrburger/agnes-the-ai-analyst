import { matchesAllTerms } from '../../patterns/quickFilter'
import type { PersonMatch, ShareTarget } from './api'
import type { SharingDraft, SharingRole } from './sharing'

export const SHARING_ROLES: { value: SharingRole; label: string; hint: string }[] = [
  { value: 'read', label: 'Reader', hint: 'Opens and reads the artifact' },
  { value: 'contribute', label: 'Commenter', hint: 'Reads and adds comments' },
  {
    value: 'manage',
    label: 'Editor',
    hint: 'Publishes versions and changes settings. Cannot change sharing.',
  },
]

export const REQUEST_ROLES: { value: SharingRole; param: string; label: string }[] = [
  { value: 'read', param: 'reader', label: 'Reader' },
  { value: 'contribute', param: 'commenter', label: 'Commenter' },
  { value: 'manage', param: 'editor', label: 'Editor' },
]

export function requestRole(param: string | undefined): SharingRole {
  return REQUEST_ROLES.find((role) => role.param === param)?.value ?? 'read'
}

export function requestRoleLabel(value: SharingRole | string | null | undefined): string {
  return REQUEST_ROLES.find((role) => role.value === value)?.label ?? 'Reader'
}

export type ShareTargetOption =
  | { key: string; label: string; person: PersonMatch; group?: never }
  | { key: string; label: string; group: ShareTarget; person?: never }

export function shareTargets(
  draft: SharingDraft,
  groups: ShareTarget[],
  people: PersonMatch[],
  query: string,
): ShareTargetOption[] {
  const held = (
    kind: 'group' | 'person',
    match: (grant: SharingDraft['grants'][number]) => boolean,
  ) => draft.grants.some((grant) => grant.kind === kind && !grant.removed && match(grant))
  return [
    ...groups
      .filter(
        (group) =>
          !group.is_everyone &&
          !held('group', (grant) => grant.id === group.id) &&
          matchesAllTerms([group.name], query),
      )
      .map((group) => ({ key: `group:${group.id}`, label: group.name, group })),
    ...people
      .filter(
        (person) =>
          !held('person', (grant) => grant.email?.toLowerCase() === person.email.toLowerCase()),
      )
      .map((person) => ({
        key: `person:${person.user_id}`,
        label: person.name || person.email,
        person,
      })),
  ]
}
