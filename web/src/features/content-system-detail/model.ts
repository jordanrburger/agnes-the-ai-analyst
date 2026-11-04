import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type ContentSystemPage = components['schemas']['ContentSystemPage']

export const contentSystemPageApi = (api: ApiClient) => ({
  page: (ref: string): Promise<ContentSystemPage> =>
    unwrap(
      api.GET('/api/content-systems/{ref}/page', {
        params: { path: { ref } },
        pathSerializer: (pathname) =>
          pathname.replace('{ref}', ref.split('/').map(encodeURIComponent).join('/')),
      }),
    ),
})

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

export const text = (value: unknown): string =>
  typeof value === 'string' || typeof value === 'number' ? String(value) : ''

export const texts = (value: unknown): string[] =>
  Array.isArray(value) ? value.map(text).filter(Boolean) : []

export const records = (value: unknown): Record<string, unknown>[] =>
  Array.isArray(value) ? value.filter(isRecord) : []

export const record = (value: unknown): Record<string, unknown> => (isRecord(value) ? value : {})

export interface SectionMark {
  id: string
  title: string
  presence: string
  maxWords: string
}

export const sectionMarks = (payload: Record<string, unknown>): Map<string, SectionMark> =>
  new Map(
    records(payload.sections).map((section) => [
      text(section.id),
      {
        id: text(section.id),
        title: text(section.title),
        presence: text(section.presence),
        maxWords: text(section.max_words),
      },
    ]),
  )

const MARKER = /^[ \t]*<!--\s*cs:([a-z0-9-]+)\s*-->[ \t]*$/gm

export const exampleSource = (
  markdown: string,
  marks: Map<string, SectionMark>,
  structure: boolean,
): string =>
  markdown.replace(MARKER, (_, id: string) => {
    if (!structure) return ''
    const mark = marks.get(id)
    if (!mark) return ''
    const parts = [`Section: ${mark.title}`, mark.presence]
    if (mark.maxWords) parts.push(`≤${mark.maxWords} words`)
    return `\n> **${parts.join(' · ')}**\n`
  })

export const howToUse = (page: ContentSystemPage): string => {
  const style = page.content_kind === 'style'
  const how = style ? `in the ${page.title} writing style` : `it as a ${page.title}`
  const field = style ? 'Writing style' : 'Document type'
  const flag = style ? '--writing-style' : '--content-system'
  return `Use it: ask your agent to write ${how}, or pick it under ${field} when you add an artifact. From the command line: \`${flag} ${page.ref}\`.`
}
