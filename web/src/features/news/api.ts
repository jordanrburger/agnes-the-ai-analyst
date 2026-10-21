import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import { unwrap } from '../../api/errors'
import type { ServerSanitizedHtml } from '../../patterns/ProseView'

export type PublishedNews = Omit<components['schemas']['PublishedNews'], 'content' | 'intro'> & {
  content: ServerSanitizedHtml
  intro: ServerSanitizedHtml
}

export function newsApi(api: ApiClient) {
  return {
    published: (): Promise<PublishedNews> => unwrap(api.GET('/api/news')) as Promise<PublishedNews>,
  }
}

export function newsMeta(news: PublishedNews): string {
  const published = news.published_at ? ` · published ${news.published_at.slice(0, 10)}` : ''
  const by = news.published_by ? ` by ${news.published_by}` : ''
  return `Version ${news.version}${published}${by}`
}
