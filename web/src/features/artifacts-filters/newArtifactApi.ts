import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import { listAllDesignSystems } from './api'
import type { ContentSystemRow } from './ContentSystems'
import type { DesignSystemRow } from './DesignSystems'

export type NewArtifactBody = components['schemas']['ArtifactCreate']
export type CreatedArtifact = components['schemas']['ArtifactOut']
export type ContentKind = 'structure' | 'style'
export type Visibility = 'instance' | 'public'

export const NEW_ARTIFACT_KEYS = {
  contentSystems: (kind: ContentKind) => ['artifacts-filters', 'new-artifact', kind] as const,
  designSystems: ['artifacts-filters', 'design-systems'] as const,
}

const CONTENT_SYSTEMS_LIMIT = 200

export function newArtifactApi(api: ApiClient) {
  return {
    contentSystems: async (kind: ContentKind): Promise<ContentSystemRow[]> => {
      const all: ContentSystemRow[] = []
      for (let offset = 0; ; offset += CONTENT_SYSTEMS_LIMIT) {
        const res = (await unwrap(
          api.GET('/api/content-systems', {
            params: { query: { kind, limit: CONTENT_SYSTEMS_LIMIT, offset } } as never,
          }),
        )) as { content_systems?: ContentSystemRow[] }
        const page = res.content_systems ?? []
        all.push(...page)
        if (page.length < CONTENT_SYSTEMS_LIMIT) return all
      }
    },
    designSystems: () => listAllDesignSystems(api),
    create: (body: NewArtifactBody): Promise<CreatedArtifact> =>
      unwrap(api.POST('/api/artifacts', { body })),
  }
}

export const NONE = '__none__'

export const NEW_ARTIFACT_DRAFT_KEY = 'agnes.newArtifact.draft'
const DRAFT_FRESH_MS = 5 * 60 * 1000

export interface NewArtifactDraft {
  title: string
  markdown: string
}

export function readNewArtifactDraft(now = Date.now()): NewArtifactDraft | null {
  try {
    const raw = localStorage.getItem(NEW_ARTIFACT_DRAFT_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw) as { title?: unknown; markdown?: unknown; at?: unknown }
    if (typeof parsed.markdown !== 'string' || !parsed.markdown.trim()) return null
    if (typeof parsed.at !== 'number' || now - parsed.at > DRAFT_FRESH_MS) return null
    return {
      title: typeof parsed.title === 'string' ? parsed.title : '',
      markdown: parsed.markdown,
    }
  } catch {
    return null
  }
}

export function clearNewArtifactDraft(): void {
  try {
    localStorage.removeItem(NEW_ARTIFACT_DRAFT_KEY)
  } catch {
    return
  }
}

export const FILE_TYPE_ERROR = 'Only .html/.htm or .md/.markdown files can be published.'

export function fileContentKey(name: string): 'html' | 'markdown' | null {
  const lower = name.toLowerCase()
  if (lower.endsWith('.html') || lower.endsWith('.htm')) return 'html'
  if (lower.endsWith('.md') || lower.endsWith('.markdown')) return 'markdown'
  return null
}

export function visibilityItems(publicLinks: boolean): { value: Visibility; label: string }[] {
  const items: { value: Visibility; label: string }[] = [
    { value: 'instance', label: 'Instance — everyone signed in (per sharing)' },
  ]
  if (publicLinks) items.push({ value: 'public', label: 'Public — anyone with the link' })
  return items
}

export function contentSystemItems(rows: ContentSystemRow[]): { value: string; label: string }[] {
  return [
    { value: NONE, label: 'None' },
    ...rows.map((row) => ({ value: row.ref, label: `${row.title} · ${row.ref}` })),
  ]
}

export function designSystemItems(rows: DesignSystemRow[]): { value: string; label: string }[] {
  return [
    { value: NONE, label: 'None — Agnes default styling' },
    ...rows
      .filter((row) => row.head_version)
      .map((row) => ({
        value: `${row.id}@${row.head_version}`,
        label: `${row.name} (${row.slug}) · v${row.head_version}`,
      })),
  ]
}

export function createErrorMessage(error: unknown): string {
  const fallback = 'Could not create the Artifact'
  if (error instanceof ApiError) {
    const detail = error.detail
    if (detail && typeof detail === 'object') {
      const d = detail as { message?: unknown; error?: unknown; hint?: unknown }
      const head =
        (typeof d.message === 'string' && d.message) ||
        (typeof d.error === 'string' && d.error) ||
        fallback
      return typeof d.hint === 'string' && d.hint ? `${head} (${d.hint})` : head
    }
    if (typeof detail === 'string' && detail) return detail
    return `${fallback} (HTTP ${error.status})`
  }
  return `${fallback}: ${error instanceof Error ? error.message : String(error)}`
}
