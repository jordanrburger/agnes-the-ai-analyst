import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import { field, optional, type DraftValues, type StudioDomainDetail } from './model'

type Submit = (values: DraftValues, dryRun: boolean) => Promise<unknown>

const submitters = (api: ApiClient, domain: StudioDomainDetail): Record<string, Submit> => ({
  '/api/admin/data-packages': (values) =>
    unwrap(
      api.POST('/api/admin/data-packages', {
        body: {
          name: field(values, 'name'),
          slug: field(values, 'slug'),
          description: optional(values, 'description'),
        },
      }),
    ),
  '/api/admin/mcp-sources': (values) =>
    unwrap(
      api.POST('/api/admin/mcp-sources', {
        body: {
          name: field(values, 'name'),
          transport: field(values, 'transport'),
          url: optional(values, 'url'),
          enabled: true,
        },
      }),
    ),
  '/api/marketplaces': (values) =>
    unwrap(
      api.POST('/api/marketplaces', {
        body: {
          name: field(values, 'name'),
          slug: field(values, 'slug'),
          url: field(values, 'url'),
          curator_name: optional(values, 'curator_name'),
          curator_email: optional(values, 'curator_email'),
        },
      }),
    ),
  '/api/admin/memory-domains': (values) =>
    unwrap(
      api.POST('/api/admin/memory-domains', {
        body: {
          name: field(values, 'name'),
          slug: field(values, 'slug'),
          description: optional(values, 'description'),
        },
      }),
    ),
  '/api/semantic-models/apply': (values) =>
    unwrap(
      api.POST('/api/semantic-models/apply', {
        body: { document: field(values, 'document'), description: optional(values, 'description') },
      }),
    ),
  '/api/store/entities/from-markdown': (values, dryRun) =>
    unwrap(
      api.POST('/api/store/entities/from-markdown', {
        body: {
          type: domain.slug === 'agent' ? 'agent' : 'skill',
          name: field(values, 'name'),
          description: optional(values, 'description'),
          category: optional(values, 'category'),
          skill_md: field(values, 'skill_md'),
          dry_run: dryRun,
          include_llm: false,
          access: 'everyone',
          publisher_kind: 'user',
        },
      }),
    ),
})

export const studioBuilderApi = (api: ApiClient) => ({
  domain: (slug: string): Promise<StudioDomainDetail> =>
    unwrap(api.GET('/api/studio/domains/{slug}', { params: { path: { slug } } })),
  submit: (domain: StudioDomainDetail, values: DraftValues, dryRun = false): Promise<unknown> => {
    const send = submitters(api, domain)[domain.endpoint]
    if (!send) return Promise.reject(new Error(`No create action for ${domain.endpoint}`))
    return send(values, dryRun)
  },
  suggest: (domain: StudioDomainDetail, payload: DraftValues): Promise<unknown> =>
    unwrap(api.POST('/api/studio/suggestions', { body: { domain: domain.slug, payload } })),
  openSession: (profile: string): Promise<{ ws_url: string }> =>
    unwrap(
      api.POST('/api/chat/sessions', { body: { surface: 'web', memory_off: false, profile } }),
    ),
})

export type StudioBuilderApi = ReturnType<typeof studioBuilderApi>
