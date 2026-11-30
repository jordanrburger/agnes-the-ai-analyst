import type { ApiClient } from './api/client'
import { dropGateAnswer, readArtifactForGate } from './artifactOpen'
import {
  type Bootstrap,
  type FeatureOffInfo,
  type PageError,
  PageErrorSchema,
  routeEntryFor,
} from './bootstrap'
import { appDetailPage } from './features/data-app-detail/paths'
import { NOT_FOUND } from './features/error-page/notFound'
import { foldText } from './patterns/quickFilter'
import { templateParams } from './routePattern'

export type Gate =
  | { state: 'open' }
  | { state: 'off'; off: FeatureOffInfo }
  | { state: 'not_found'; error?: PageError }
  | { state: 'forbidden'; error?: PageError }
  | { state: 'leave'; href: string }

export const OPEN: Gate = { state: 'open' }

type RouteEntry = Bootstrap['routes'][number]
type Params = Record<string, string>
type Answer = Promise<{ response: Response; data?: unknown }>

interface EntityCheck {
  get: (api: ApiClient, p: Params, search: URLSearchParams, viewer?: boolean) => Answer
  exists?: (data: unknown, p: Params) => boolean
  allowed?: (data: unknown) => boolean
  forbiddenIsNotFound?: boolean
  notFound?: (p: Params) => PageError
  searchKeys?: string[]
  moved?: (data: unknown, p: Params, search: URLSearchParams) => string | null
}

const path = <T extends Params>(values: T) => ({ params: { path: values } })

type TopicList = { topics?: { id: string; area: string | null }[] } | undefined

const slugOf = (name: string) =>
  foldText(name)
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-|-$/g, '')

export const ENTITY_CHECKS: Record<string, EntityCheck> = {
  topic: {
    get: (api) => api.GET('/api/knowledge/topics'),
    exists: (data, p) => ((data as TopicList)?.topics ?? []).some((t) => t.id === p.topic),
  },
  subject: {
    get: (api) => api.GET('/api/knowledge/topics'),
    exists: (data, p) =>
      ((data as TopicList)?.topics ?? []).some(
        (t) => t.area !== null && slugOf(t.area) === p.subject,
      ),
  },
  server_config_area: {
    get: (api) => api.GET('/api/admin/server-config/settings'),
    exists: (data, p) =>
      ((data as { areas?: { id: string }[] } | undefined)?.areas ?? []).some(
        (area) => area.id === p.area,
      ),
  },
  data_package: {
    get: (api, p) =>
      api.GET('/api/admin/data-packages/{pkg_id}', path({ pkg_id: p.package_id ?? '' })),
  },
  artifact: {
    get: (api, p, _search, viewer = false) => readArtifactForGate(api, p.artifact_id ?? '', viewer),
    notFound: (p) => ({
      ...NOT_FOUND,
      reason: { kind: 'artifact_unavailable', share: p.artifact_id ?? '' },
    }),
  },
  artifact_ask: {
    get: (api, p, search) =>
      api.GET('/api/artifacts/{artifact_id}/ask-context', {
        params: {
          path: { artifact_id: p.artifact_id ?? '' },
          query: { v: search.get('v') ?? undefined },
        },
      }),
    searchKeys: ['v'],
  },
  decision_offer: {
    get: (api, p) =>
      api.GET('/api/decision-offers/{offer_id}', path({ offer_id: p.offer_id ?? '' })),
  },
  decision_item: {
    get: (api) => api.GET('/api/decision-offers'),
  },
  directory_person: {
    get: (api, p) => api.GET('/api/directory/person', { params: { query: { email: p.id ?? '' } } }),
  },
  people_group: {
    get: (api, p) =>
      api.GET('/api/directory/groups/{group_id}', {
        params: { path: { group_id: p.id ?? '' }, query: { limit: 1 } },
      }),
  },
  studio_domain: {
    get: (api, p) => api.GET('/api/studio/domains/{slug}', path({ slug: p.domain ?? '' })),
  },
  mcp_source: {
    get: (api, p) =>
      api.GET('/api/mcp/passthrough/sources/{source_id}', path({ source_id: p.source_id ?? '' })),
  },
  admin_mcp_source: {
    get: (api, p) =>
      api.GET('/api/admin/mcp-sources/{source_id}', path({ source_id: p.source_id ?? '' })),
  },
  admin_mcp_source_editable: {
    get: (api, p) =>
      api.GET('/api/admin/mcp-sources/{source_id}', path({ source_id: p.source_id ?? '' })),
    allowed: (data) =>
      !(data as { purchased_access_id?: string | null } | undefined)?.purchased_access_id,
  },
  content_system: {
    get: (api, p) => {
      const ref = p._splat ?? ''
      return api.GET('/api/content-systems/{ref}/page', {
        params: { path: { ref } },
        pathSerializer: (pathname) =>
          pathname.replace('{ref}', ref.split('/').map(encodeURIComponent).join('/')),
      })
    },
  },
  mcp_tool: {
    get: (api, p) => api.GET('/api/admin/mcp-tools/{tool_id}', path({ tool_id: p.tool_id ?? '' })),
  },
  table: {
    get: (api, p) =>
      api.GET('/api/catalog/tables/{table_id}', path({ table_id: p.table_id ?? '' })),
  },
  collection_by_slug: {
    get: (api, p) => api.GET('/api/library/collections/{slug}', path({ slug: p.slug ?? '' })),
  },
  collection_file: {
    get: (api, p) =>
      api.GET(
        '/api/library/collections/{slug}/files/{file_id}',
        path({ slug: p.slug ?? '', file_id: p.file_id ?? '' }),
      ),
  },
  memory_domain_by_slug: {
    get: (api, p) =>
      api.GET('/api/memory/domains/{slug}', {
        params: { path: { slug: p.slug ?? '' }, query: { track: false } },
      }),
  },
  data_package_by_slug: {
    get: (api, p) => api.GET('/api/data-packages/{slug}/detail', path({ slug: p.slug ?? '' })),
  },
  store_entity: {
    get: (api, p) =>
      api.GET('/api/marketplace/flea/{entity_id}/viewer', path({ entity_id: p.entity_id ?? '' })),
  },
  store_entity_edit: {
    get: (api, p) =>
      api.GET('/api/marketplace/flea/{entity_id}/edit', path({ entity_id: p.entity_id ?? '' })),
  },
  store_entity_inner: {
    get: (api, p) =>
      api.GET('/api/marketplace/flea/{entity_id}/viewer', path({ entity_id: p.entity_id ?? '' })),
  },
  curated_plugin: {
    get: (api, p) =>
      api.GET(
        '/api/marketplace/curated/{marketplace_id}/{plugin_name}',
        path({ marketplace_id: p.marketplace_id ?? '', plugin_name: p.plugin_name ?? '' }),
      ),
  },
  store_submission: {
    get: (api, p) =>
      api.GET(
        '/api/admin/store/submissions/{submission_id}/detail',
        path({ submission_id: p.submission_id ?? '' }),
      ),
  },
  wallet_purchase: {
    get: (api, p) =>
      api.GET(
        '/api/v1/wallet/finance/purchases/{purchase_id}',
        path({ purchase_id: p.purchase_id ?? '' }),
      ),
  },
  user: {
    get: (api, p) => api.GET('/api/users/{user_id}', path({ user_id: p.user_id ?? '' })),
  },
  service_account: {
    get: (api, p) =>
      api.GET(
        '/api/admin/service-accounts/{service_account_id}',
        path({ service_account_id: p.service_account_id ?? '' }),
      ),
  },
  wallet_person: {
    get: (api, p) =>
      api.GET('/api/v1/wallet/finance/people/{user_id}', path({ user_id: p.user_id ?? '' })),
  },
  wallet_merchant: {
    get: (api, p) =>
      api.GET('/api/v1/wallet/merchants/{merchant_id}', path({ merchant_id: p.merchant_id ?? '' })),
  },
  wallet_mandate: {
    get: (api, p) =>
      api.GET(
        '/api/v1/wallet/finance/mandates/{mandate_id}',
        path({ mandate_id: p.mandate_id ?? '' }),
      ),
  },
  semantic_model: {
    get: (api, p, search) =>
      p._splat
        ? api.GET('/api/semantic-models/{slug}/objects/{object_id}', {
            params: {
              path: { slug: p.slug ?? '', object_id: p._splat },
              query: { model_id: search.get('model_id') ?? undefined },
            },
          })
        : api.GET('/api/semantic-models/{slug}/overview', {
            params: {
              path: { slug: p.slug ?? '' },
              query: { model_id: search.get('model_id') ?? undefined },
            },
          }),
    searchKeys: ['model_id'],
  },
  metric: {
    get: (api, p) => api.GET('/api/metrics/{metric_id}', path({ metric_id: p._splat ?? '' })),
    forbiddenIsNotFound: true,
  },
  certified_query: {
    get: (api, p) =>
      api.GET('/api/certified-queries/{query_id}', path({ query_id: p._splat ?? '' })),
    forbiddenIsNotFound: true,
  },
  definition: {
    get: (api, p) => {
      const [kind = '', ...rest] = (p._splat ?? '').split('/')
      const id = rest.join('/')
      if (kind === 'metric') return api.GET('/api/metrics/{metric_id}', path({ metric_id: id }))
      if (kind === 'query')
        return api.GET('/api/certified-queries/{query_id}', path({ query_id: id }))
      return api.GET('/api/glossary')
    },
    exists: (data, p) => {
      const [kind = '', ...rest] = (p._splat ?? '').split('/')
      if (kind === 'metric' || kind === 'query') return true
      if (kind !== 'term') return false
      const id = rest.join('/')
      return ((data as { terms?: { id: string }[] } | undefined)?.terms ?? []).some(
        (term) => term.id === id,
      )
    },
    forbiddenIsNotFound: true,
  },
  company_decision: {
    get: (api, p) => api.GET('/api/decisions/{decision_id}', path({ decision_id: p._splat ?? '' })),
    forbiddenIsNotFound: true,
  },
  decision_request: {
    get: (api, p) =>
      api.GET('/api/decision-requests/{request_id}', path({ request_id: p.request_id ?? '' })),
    forbiddenIsNotFound: true,
  },
  schedule_proposal: {
    get: (api, p) =>
      api.GET(
        '/api/v1/schedule-proposals/{proposal_id}',
        path({ proposal_id: p.proposal_id ?? '' }),
      ),
    forbiddenIsNotFound: true,
  },
  workflow: {
    get: (api, p) =>
      api.GET('/api/workflows/{artifact_id}', {
        params: { path: { artifact_id: p.artifact_id ?? '' } as never },
      }),
    forbiddenIsNotFound: true,
  },
  workflow_form: {
    get: (api, p) =>
      api.GET('/api/workflows/{artifact_id}/form', path({ artifact_id: p.artifact_id ?? '' })),
    forbiddenIsNotFound: true,
  },
  workflow_task: {
    get: (api, p) => api.GET('/api/workflow-tasks/{task_id}', path({ task_id: p.task_id ?? '' })),
    forbiddenIsNotFound: true,
  },
  workflow_approval: {
    get: (api, p) =>
      api.GET('/api/workflow-approvals/{approval_id}', path({ approval_id: p.approval_id ?? '' })),
    forbiddenIsNotFound: true,
  },
  workflow_consent_request: {
    get: (api, p) =>
      api.GET(
        '/api/workflows/{artifact_id}/consent-request',
        path({ artifact_id: p.artifact_id ?? '' }),
      ),
    forbiddenIsNotFound: true,
  },
  workflow_run: {
    get: (api, p) => api.GET('/api/workflow-runs/{run_id}', path({ run_id: p.run_id ?? '' })),
    forbiddenIsNotFound: true,
  },
  data_app: {
    get: (api, p) => api.GET('/api/data-apps/{slug}', path({ slug: p.slug ?? '' })),
    moved: (data, p, search) =>
      (data as { opens_in_admin?: boolean | null } | undefined)?.opens_in_admin === true
        ? `${appDetailPage(p.slug ?? '', true)}${search.size ? `?${search}` : ''}`
        : null,
  },
  chat_channel: {
    get: (api, p) =>
      api.GET('/api/v1/chat-channels/{channel_id}', path({ channel_id: p.channel_id ?? '' })),
    forbiddenIsNotFound: true,
  },
  doc_page: {
    get: (api, p) => api.GET('/api/documentation/{slug}', path({ slug: p.slug ?? '' })),
  },
  agnes_features_page: {
    get: (api, p) => api.GET('/api/agnes-features/{slug}', path({ slug: p.slug ?? '' })),
  },
  recipe: {
    get: (api, p) =>
      api.GET('/api/admin/recipes/{recipe_id}', path({ recipe_id: p.recipe_id ?? '' })),
  },
  recipe_by_slug: {
    get: (api, p) => api.GET('/api/recipes/{slug}/detail', path({ slug: p.slug ?? '' })),
  },
  memory_proposal: {
    get: (api, p) =>
      api.GET('/api/memory/proposals/{proposal_id}', path({ proposal_id: p.proposal_id ?? '' })),
  },
  memory_item: {
    get: (api, p) => api.GET('/api/memory/items/{item_id}', path({ item_id: p.item_id ?? '' })),
  },
  working_copy: {
    get: (api, p) =>
      api.GET(
        '/api/artifacts/working-copies/{working_copy_id}',
        path({ working_copy_id: p.working_copy_id ?? '' }),
      ),
    forbiddenIsNotFound: true,
  },
  artifact_access_request: {
    get: (api, p) =>
      api.GET(
        '/api/artifacts/access-requests/{request_id}',
        path({ request_id: p.request_id ?? '' }),
      ),
    forbiddenIsNotFound: true,
  },
  artifact_action: {
    get: (api, p) =>
      api.GET('/api/artifacts/{artifact_id}', {
        params: { path: { artifact_id: p.artifact_id ?? '' } as never },
      }),
    forbiddenIsNotFound: true,
  },
  session_transcript: {
    get: (api, p) =>
      api.GET(
        '/api/admin/sessions/{username}/{session_file}/transcript',
        path({ username: p.username ?? '', session_file: p.session_file ?? '' }),
      ),
  },
}

const WALLET_ACCESS = new Set(['wallet', 'wallet_settings'])
const AGENTS_BUILDER_KEYS = ['new', 'template']
const LIBRARY_BANDS = new Set([
  'apps',
  'skills',
  'plugins',
  'connections',
  'agents',
  'capabilities',
])
const LIBRARY_MOVED_KINDS = new Set(['data_app', 'skill', 'plugin', 'mcp_source'])
const NAMED_SECTIONS = new Set(['data_package', 'recipe', 'memory_domain', 'skill', 'plugin'])

function libraryMoves(bootstrap: Bootstrap, search: URLSearchParams): boolean {
  const section = search.get('section') ?? ''
  const scope = search.get('scope') ?? ''
  const view = search.get('view') ?? ''
  if (section === 'agent' || (search.get('new') ?? '').trim()) return true
  if (bootstrap.switches?.named_browse_destinations)
    return NAMED_SECTIONS.has(section) || scope === 'available' || view === 'connections'
  if (!bootstrap.switches?.plugins_destination) return false
  const kind = (search.get('sel') ?? '').split(':', 1)[0] ?? ''
  return (
    LIBRARY_BANDS.has(view) ||
    LIBRARY_MOVED_KINDS.has(section) ||
    LIBRARY_MOVED_KINDS.has(kind) ||
    scope === 'available' ||
    scope === 'mine' ||
    search.get('stack') === 'in_stack'
  )
}

export function loginHref(pathname: string, search: string): string {
  return `/login?next=${encodeURIComponent(pathname + search)}`
}

export function offFor(
  bootstrap: Bootstrap,
  feature: string,
  pathname: string,
): FeatureOffInfo | undefined {
  const off = bootstrap.flags?.off?.[feature]
  if (!off || (pathname.startsWith('/admin') && !bootstrap.user.is_admin)) return undefined
  const named = Object.entries(bootstrap.flags?.off_paths ?? {}).find(
    ([prefix]) => pathname === prefix || pathname.startsWith(`${prefix}/`),
  )
  return named ? { ...off, ...named[1] } : off
}

export function retiredBuilderTarget(search: URLSearchParams): string {
  if (search.get('open')) {
    const kept = new URLSearchParams()
    for (const key of ['open', 'section', 'schedule', 'new_schedule', 'focus', 'tool'])
      if (search.get(key)) kept.set(key, search.get(key) ?? '')
    return `/agents/settings?${kept.toString()}`
  }
  const template = search.get('template')
  return template
    ? `/agents?${new URLSearchParams({ view: 'templates', tpl: template }).toString()}`
    : '/agents'
}

export function clientRedirect(
  bootstrap: Bootstrap,
  entry: RouteEntry,
  search: URLSearchParams,
  pathname: string,
): string | null {
  const retired = bootstrap.switches?.agent_builder_retired ?? false
  if (entry.redirect === 'agents_builder') {
    if (retired) {
      if (search.get('open') && search.get('section'))
        return `/agents/settings?${search.toString()}`
      if (search.get('template'))
        return retiredBuilderTarget(new URLSearchParams({ template: search.get('template') ?? '' }))
      return search.get('new') ? '/agents' : null
    }
    const opens =
      (search.get('open') && search.get('section')) ||
      AGENTS_BUILDER_KEYS.some((key) => search.get(key))
    return opens ? `/agents/build?${search.toString()}` : null
  }
  if (entry.redirect === 'agent_builder' && retired) return retiredBuilderTarget(search)
  if (entry.redirect === 'library_named') {
    return libraryMoves(bootstrap, search) ? `${pathname}?${search.toString()}` : null
  }
  return null
}

export function featureGate(bootstrap: Bootstrap, entry: RouteEntry, pathname: string): Gate {
  const flags = bootstrap.flags
  if (!flags) return OPEN
  if (entry.requires && flags.requires?.[entry.requires] === false) return { state: 'forbidden' }
  if (entry.guard && flags.guards[entry.guard] === false) {
    const off = offFor(bootstrap, entry.guard, pathname)
    if (off) return { state: 'off', off }
    if (flags.not_found.includes(entry.guard)) return { state: 'not_found' }
    return { state: 'leave', href: '/' }
  }
  if (entry.access && flags.access[entry.access] === false) {
    const off = WALLET_ACCESS.has(entry.access) ? offFor(bootstrap, 'wallet', pathname) : undefined
    return off ? { state: 'off', off } : { state: 'forbidden' }
  }
  return OPEN
}

export function pageOpens(bootstrap: Bootstrap, path: string): boolean {
  const entry = routeEntryFor(bootstrap, path)
  return !entry || featureGate(bootstrap, entry, path).state === 'open'
}

export function gateForStatus(
  status: number,
  check: EntityCheck,
  href: string,
  params: Params = {},
): Gate {
  if (status === 401) return { state: 'leave', href }
  if (status === 404)
    return check.notFound
      ? { state: 'not_found', error: check.notFound(params) }
      : { state: 'not_found' }
  if (status === 403)
    return check.forbiddenIsNotFound ? { state: 'not_found' } : { state: 'forbidden' }
  return OPEN
}

export async function entityGate(
  api: ApiClient,
  entry: RouteEntry,
  pathname: string,
  search: URLSearchParams,
  viewer = false,
): Promise<Gate> {
  const check = entry.entity ? ENTITY_CHECKS[entry.entity] : undefined
  const params = check ? templateParams(entry.path, pathname) : null
  if (!check || !params) return OPEN
  try {
    const { response, data } = await check.get(api, params, search, viewer)
    if (response.ok && check.exists && !check.exists(data, params)) return { state: 'not_found' }
    const moved = response.ok && entry.redirect && check.moved?.(data, params, search)
    if (moved) return { state: 'leave', href: moved }
    if (response.ok && check.allowed && !check.allowed(data)) return { state: 'forbidden' }
    return gateForStatus(
      response.status,
      check,
      loginHref(pathname, search.size ? `?${search}` : ''),
      params,
    )
  } catch {
    return OPEN
  }
}

export async function explainRefusal(
  api: ApiClient,
  pathname: string,
  searchStr: string,
): Promise<Gate> {
  try {
    const { data } = await api.GET('/api/page-data/refusal', {
      params: { query: { path: pathname + searchStr } },
    })
    const error = PageErrorSchema.safeParse(data?.error)
    return error.success ? { state: 'forbidden', error: error.data } : { state: 'forbidden' }
  } catch {
    return { state: 'forbidden' }
  }
}

export function gateKey(entry: RouteEntry, pathname: string, search: URLSearchParams): string {
  const keys = (entry.entity && ENTITY_CHECKS[entry.entity]?.searchKeys) || []
  return [pathname, ...keys.map((key) => `${key}=${search.get(key) ?? ''}`)].join('&')
}

export interface GateMemory {
  firstLoad: boolean
  key: string | null
  gate: Gate
  pageData: Map<string, Partial<Bootstrap>>
}

export function createGateMemory(): GateMemory {
  return { firstLoad: true, key: null, gate: OPEN, pageData: new Map() }
}

export async function clientGate(
  bootstrap: Bootstrap,
  api: ApiClient,
  memory: GateMemory,
  pathname: string,
  searchStr: string,
): Promise<Gate> {
  const serverRedirected = memory.firstLoad
  memory.firstLoad = false
  dropGateAnswer(api)
  const entry = routeEntryFor(bootstrap, pathname)
  if (!entry?.spa) return OPEN
  const search = new URLSearchParams(searchStr)
  const redirect = serverRedirected ? null : clientRedirect(bootstrap, entry, search, pathname)
  if (redirect) return { state: 'leave', href: redirect }
  const feature = featureGate(bootstrap, entry, pathname)
  if (feature.state === 'forbidden') return explainRefusal(api, pathname, searchStr)
  if (feature.state !== 'open') return feature
  const key = gateKey(entry, pathname, search)
  if (memory.key === key) return memory.gate
  const checked = await entityGate(
    api,
    entry,
    pathname,
    search,
    entry.path === '/artifacts/{artifact_id}' && bootstrap.switches?.artifact_viewer === true,
  )
  const gate =
    checked.state === 'forbidden' ? await explainRefusal(api, pathname, searchStr) : checked
  memory.key = key
  memory.gate = gate
  return gate
}
