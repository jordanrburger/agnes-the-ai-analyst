import { isStoredFileName, readableFileName } from '../../patterns/fileName'
import { TITLE_ACRONYMS } from '../../patterns/titleText'
import type { Entry } from './types'

const SLUG = /^[a-z0-9]+(?:-[a-z0-9]+)+$/
const SNAKE = /^[a-z0-9]+(?:[_-][a-z0-9]+)+$/
const SLUG_KINDS = new Set(['skill', 'plugin'])

export function humanize(slug: string): string {
  return slug
    .split(/[-_]/)
    .map((word, i) =>
      TITLE_ACRONYMS.has(word)
        ? word.toUpperCase()
        : i === 0
          ? word.charAt(0).toUpperCase() + word.slice(1)
          : word,
    )
    .join(' ')
}

export const hasSlugName = (entry: Entry) =>
  (SLUG_KINDS.has(entry.section.key) && SLUG.test(entry.name)) ||
  (entry.section.key === 'mcp_source' && SNAKE.test(entry.name))

export const hasStoredName = (entry: Entry) =>
  !entry.page.is_folder &&
  (!!entry.page.file_kind || entry.section.key === 'files') &&
  isStoredFileName(entry.name)

export const displayName = (entry: Entry) =>
  hasSlugName(entry)
    ? humanize(entry.name)
    : hasStoredName(entry)
      ? readableFileName(entry.name, { kind: entry.page.type_label, at: entry.page.added_iso })
      : entry.name

export const ORGANIZATION_OWNER = 'Your organization'
const ORGANIZATION_OWNERS = new Set(['Your workspace', 'Your organization', 'Organization'])

export const isOrganizationOwner = (label: string) => ORGANIZATION_OWNERS.has(label)

export const publishedByOrganization = (entry: Entry) =>
  entry.section.key !== 'mcp_source' &&
  (entry.page.trust_level === 'org' || entry.page.marketplace_builtin === true)

export const ownerName = (label: string) =>
  isOrganizationOwner(label) ? ORGANIZATION_OWNER : label

export const SECTION_HINTS: Record<string, string> = {
  skill: 'Instructions your agents follow for one kind of task.',
  plugin: 'Bundles of skills and commands that install together.',
  files: 'Documents you uploaded and files your agents saved.',
  memory_domain: 'Knowledge your admins keep about how the company works.',
}

export const KIND_ORDER = [
  'data_package',
  'recipe',
  'data_app_table',
  'files',
  'memory_domain',
  'mcp_source',
  'skill',
  'plugin',
  'data_app',
]
