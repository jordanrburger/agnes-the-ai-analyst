import { httpHref, subjectTitle, type DockTarget } from './artifactTarget'
import type { ConversationArtifact, HistoryMessage } from './model'

export const STRIP_VISIBLE = 2

export const STRIP_LABEL_HINT =
  "What the agent read, commented on or published, from this conversation's most recent 500 messages (the server's ARTIFACTS_WINDOW)."

const ROLES: readonly string[] = ['discussed', 'new version', 'commented', 'read']

export interface RoleBadge {
  key: string
  text: string
  href: string
}

export const rowTitle = (item: ConversationArtifact): string => subjectTitle(item.title)

export const rowVersion = (item: ConversationArtifact): string | null =>
  typeof item.version === 'number' && Number.isInteger(item.version) ? `v${item.version}` : null

export const roleBadges = (item: ConversationArtifact): RoleBadge[] =>
  item.roles
    .filter((role) => ROLES.includes(role))
    .map((role) => ({
      key: role,
      text:
        role === 'new version' &&
        typeof item.new_version === 'number' &&
        Number.isInteger(item.new_version)
          ? `new version v${item.new_version}`
          : role,
      href: role === 'commented' ? httpHref(item.comment_url) : '',
    }))

const isVersion = (value: unknown): value is number =>
  typeof value === 'number' && Number.isInteger(value)

export const rowActivity = (item: ConversationArtifact): string => {
  const on = isVersion(item.version) ? ` v${item.version}` : ''
  if (item.roles.includes('new version'))
    return isVersion(item.new_version) ? `Published v${item.new_version}` : 'Published'
  if (item.roles.includes('commented')) return `Commented on${on}`
  if (item.roles.includes('discussed')) return `Discussed${on}`
  if (item.roles.includes('read')) return `Read${on}`
  return on.trim()
}

export const moreLabel = (count: number, expanded: boolean): string =>
  expanded ? 'Show fewer' : `${count} artifacts`

export const artifactsFromHistory = (
  rows: readonly HistoryMessage[],
): readonly ConversationArtifact[] | null => {
  const carrying = rows.filter((row) => row.role === 'assistant' && Array.isArray(row.artifacts))
  const newest = carrying.reduce<HistoryMessage | null>(
    (best, row) => (!best || (row.created_at ?? '') >= (best.created_at ?? '') ? row : best),
    null,
  )
  return newest?.artifacts ?? null
}

const matches = (item: ConversationArtifact, ref: string) =>
  item.share_id === ref || item.artifact_id === ref

const hasPublished = (item: ConversationArtifact | undefined) =>
  item !== undefined && item.roles.includes('new version')

export const publishedVersion = (
  artifacts: readonly ConversationArtifact[],
  previous: readonly ConversationArtifact[],
  target: DockTarget,
): number | null => {
  const published = artifacts.find((item) => matches(item, target.ref) && hasPublished(item))
  if (!published) return null
  const before = previous.find((item) => matches(item, target.ref))
  if (hasPublished(before) && before?.new_version === published.new_version) return null
  const version =
    typeof published.new_version === 'number' && Number.isInteger(published.new_version)
      ? published.new_version
      : published.head_version
  if (typeof version !== 'number' || !Number.isInteger(version) || version <= target.version)
    return null
  return version
}
