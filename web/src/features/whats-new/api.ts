import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import { unwrap } from '../../api/errors'
import type { ServerSanitizedHtml } from '../../patterns/ProseView'

type Schemas = components['schemas']

export type WhatsNewEntry = Omit<Schemas['WhatsNewEntryModel'], 'headline_html' | 'detail_html'> & {
  headline_html: ServerSanitizedHtml
  detail_html: ServerSanitizedHtml
}

export type WhatsNewSection = Omit<Schemas['WhatsNewSectionModel'], 'entries'> & {
  entries: WhatsNewEntry[]
}

export type WhatsNewVersion = Omit<Schemas['WhatsNewVersionModel'], 'sections'> & {
  sections: WhatsNewSection[]
}

export type WhatsNew = Omit<Schemas['WhatsNewResponse'], 'versions'> & {
  versions: WhatsNewVersion[]
}

export const PREVIEW_ENTRIES = 15

export function whatsNewApi(api: ApiClient) {
  return {
    page: (page: number): Promise<WhatsNew> =>
      unwrap(api.GET('/api/whats-new', { params: { query: { page } } })) as Promise<WhatsNew>,
  }
}

export function versionLabel(version: string): string {
  return /^\d/.test(version) ? `v${version}` : version
}
