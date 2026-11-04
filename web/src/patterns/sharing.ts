import { pluralize } from './pluralize'
export type SharingLevel = 'private' | 'groups' | 'everyone' | 'public'

export const SHARING_FIELD = 'Sharing'
export const SHARING_LEVELS: readonly SharingLevel[] = ['private', 'groups', 'everyone', 'public']

export const SHARING_LABEL: Record<SharingLevel, string> = {
  private: 'Private',
  groups: 'Groups',
  everyone: 'Everyone',
  public: 'Public link',
}

export const SHARING_LABELS: readonly string[] = SHARING_LEVELS.map((level) => SHARING_LABEL[level])

export type GrantTier = 'available' | 'required'

export const TIER_LABEL: Record<GrantTier, string> = {
  available: 'Optional',
  required: 'Automatic',
}

/** What the two tiers mean to the members who get the grant. */
export const TIER_HELP =
  'Optional: members see it and add it from their Library when they want it. Automatic: it is always in every member’s stack.'

export const SHARING_PENDING = 'Waiting for approval'
export const SHARING_PENDING_HELP = 'An admin reviews it'
export const SHARING_DECLINED = 'Declined by an admin'

const SHOWN_GROUPS = 2

export interface SharingGroups {
  names?: readonly string[]
  count?: number
}

export function sharingLabel(level: SharingLevel, groups?: SharingGroups): string {
  if (level !== 'groups') return SHARING_LABEL[level]
  const names = groups?.names ?? []
  if (names.length > 0 && names.length <= SHOWN_GROUPS) return names.join(', ')
  if (names.length > SHOWN_GROUPS)
    return `${names.slice(0, SHOWN_GROUPS - 1).join(', ')} +${names.length - SHOWN_GROUPS + 1}`
  const count = groups?.count ?? 0
  return count > 0 ? pluralize(count, 'group') : SHARING_LABEL.groups
}

export function sharingTooltip(
  level: SharingLevel,
  { instanceName, groups }: { instanceName: string; groups?: SharingGroups },
): string {
  switch (level) {
    case 'private':
      return 'Only the owner can open it.'
    case 'groups': {
      const names = groups?.names ?? []
      return names.length > 0
        ? `Members of ${names.join(', ')} can open it.`
        : 'Only the groups it is shared with can open it.'
    }
    case 'everyone':
      return `Everyone signed in to ${instanceName}.`
    case 'public':
      return 'Anyone with the link.'
  }
}

export function levelOfVisibility(visibility: string): SharingLevel {
  if (visibility === 'private') return 'private'
  if (visibility === 'workspace') return 'everyone'
  if (visibility === 'public') return 'public'
  return 'groups'
}

export function levelOfReach(
  reach: 'only_owner' | 'selected' | 'everyone' | 'public',
): SharingLevel {
  if (reach === 'only_owner') return 'private'
  if (reach === 'selected') return 'groups'
  return reach
}
