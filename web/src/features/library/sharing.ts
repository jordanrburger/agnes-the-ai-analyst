import { isOrganizationOwner, ORGANIZATION_OWNER } from './display'
import {
  levelOfVisibility,
  SHARING_PENDING,
  sharingLabel,
  sharingTooltip,
  type AccessCellProps,
  type SharingLevel,
} from '../../patterns'
import type { Entry } from './types'

export type SharingMode = 'readonly' | 'share' | 'fixed' | 'make_private' | 'plain'

const STORE_KINDS = new Set(['skill', 'plugin'])

export function canMakePrivate(entry: Entry): boolean {
  const { page } = entry
  return (
    STORE_KINDS.has(entry.kind) &&
    page.publisher_kind === 'user' &&
    (page.ownership === 'mine' || page.ownership === 'shared_by_me') &&
    page.visibility !== 'private' &&
    !page.shareable
  )
}

export function sharingMode(entry: Entry): SharingMode {
  const { page } = entry
  if (page.ownership === 'shared_with_me') return 'readonly'
  if (page.shareable && page.share_type) return 'share'
  if (page.publisher_kind === 'organization') return 'fixed'
  if (canMakePrivate(entry)) return 'make_private'
  return 'plain'
}

export const inReview = (entry: Entry) => entry.page.visibility_label === SHARING_PENDING

export const sharingLevel = (entry: Entry): SharingLevel =>
  inReview(entry) ? 'private' : levelOfVisibility(entry.page.visibility)

export const accessLabel = (entry: Entry) =>
  entry.page.visibility_label ? sharingLabel(sharingLevel(entry)) : ''

export interface SharingHandlers {
  instanceName: string
  onShare: (entry: Entry) => void
  onMakePrivate: (entry: Entry) => void
}

export function accessProps(
  entry: Entry,
  { onShare, onMakePrivate, instanceName }: SharingHandlers,
): AccessCellProps {
  const mode = sharingMode(entry)
  const { name, page } = entry
  const level = sharingLevel(entry)
  const base = { level, label: accessLabel(entry) }
  const meaning = sharingTooltip(level, { instanceName })
  if (mode === 'share')
    return {
      ...base,
      tooltip: `${meaning} Change who can see ${name}.`,
      actionLabel: `Sharing: ${base.label}. Change who can see ${name}`,
      onChange: () => onShare(entry),
    }
  if (mode === 'make_private')
    return {
      ...base,
      tooltip: `${meaning} Make ${name} private.`,
      actionLabel: `Sharing: ${base.label}. Make ${name} private`,
      menu: [{ label: 'Make private', onSelect: () => onMakePrivate(entry) }],
    }
  const tooltip =
    mode === 'readonly'
      ? `${meaning} Shared with you; only the owner can change who can see it.`
      : mode === 'fixed'
        ? `${meaning} Published as ${page.owner_label}. Change publisher attribution first to make ${name} private.`
        : meaning
  return { ...base, tooltip, actionLabel: tooltip && `Sharing: ${tooltip}`, focusable: true }
}

export const ownerLine = (entry: Entry, owner: string) =>
  isOrganizationOwner(owner)
    ? ORGANIZATION_OWNER
    : owner && entry.page.ownership === 'shared_with_me'
      ? `${owner} · shared with you`
      : owner
