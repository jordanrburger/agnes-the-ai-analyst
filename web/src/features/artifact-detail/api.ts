import type { CheckBody } from '../share-dialog/outcome'
import { postShareCheck } from '../share-dialog/useShareCheck'
import type { ApiClient } from '../../api/client'
import { irreversible, unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import type { NearbyResponse } from '../nearby/nearby'
import { z } from 'zod'
import { decideArtifactAccess } from '../artifact-access/api'

const reminderAgentList = z.union([
  z.object({
    data: z.array(
      z.object({ id: z.string(), name: z.string().nullish(), slug: z.string().nullish() }),
    ),
  }),
  z.array(z.object({ id: z.string(), name: z.string().nullish(), slug: z.string().nullish() })),
])

export type ArtifactDetail = components['schemas']['ArtifactDetail']
export type SpaceListRow = components['schemas']['ArtifactListItem']
export type SpacePlace = components['schemas']['SpaceMemberInput']
const SPACES_PAGE = 200
const SPACES_MAX = 2000
export type PageContext = components['schemas']['ArtifactPageContext']
export type ArtifactVersion = components['schemas']['ArtifactVersion']
export type VersionsResponse = components['schemas']['ArtifactVersionsResponse']
export type DiffJson = components['schemas']['ArtifactDiffJson']
export type TagCount = components['schemas']['ArtifactTagCount']
export type CommentsResponse = components['schemas']['ArtifactCommentsResponse']
export type CommentThread = components['schemas']['ArtifactCommentThread']
export type CommentStatus = components['schemas']['CommentStatusUpdate']['status']
export type CommentFilter = CommentStatus | 'all'
export type Decision = components['schemas']['app__api__artifact_decisions__DecisionOut']
export type DecisionsResponse = components['schemas']['DecisionsResponse']
export type DecisionCreate = components['schemas']['DecisionCreate']
export type DecisionUpdate = components['schemas']['DecisionUpdate']
export type DecisionDraft = components['schemas']['DecisionDraft']
export type Outcome = DecisionCreate['outcome']
export type SettingsUpdate = components['schemas']['SettingsUpdate']
export type ReaderMenuItem = components['schemas']['ArtifactReaderMenuItem']
export type SharedGroup = components['schemas']['ArtifactSharedGroup']
export type SharedPerson = components['schemas']['ArtifactSharedPerson']
export type ContextGraph = components['schemas']['ArtifactContextResponse']
export type LinksResponse = components['schemas']['ArtifactLinksResponse']
export type LinkItem = components['schemas']['ArtifactLinkItem']
export type AccessRequestItem = components['schemas']['AccessRequestItem']
export type AccessRequestDetail = components['schemas']['AccessRequestDetail']
export type ReadsResponse = components['schemas']['ArtifactReadsResponse']
export type VisitsResponse = components['schemas']['ArtifactVisitsResponse']
export type Visit = components['schemas']['ArtifactVisit']
export type Webhook = components['schemas']['ArtifactWebhook']
export type WebhookCreate = components['schemas']['WebhookCreate']
export type ArtifactGuest = components['schemas']['ArtifactGuest']
export type ArtifactGuestsResponse = components['schemas']['ArtifactGuestsResponse']
export type ArtifactGuestInvite = components['schemas']['ArtifactGuestInvite']
export type ArtifactGuestUpdate = components['schemas']['ArtifactGuestUpdate']
export type ArtifactWatch = components['schemas']['ArtifactWatch']
export type DeliveryTestResult = components['schemas']['DeliveryTestResult']
export type AuthHeader = components['schemas']['AuthHeaderIn']
export type DataPanel = components['schemas']['ArtifactDataPanel']
export type DataSettings = components['schemas']['ArtifactDataSettings']
export type DataSettingsUpdate = components['schemas']['DataSettingsUpdate']
export type DataManifest = components['schemas']['ArtifactDataResponse']
export type DataQuery = components['schemas']['ArtifactDataQuery']
export type DataFetch = components['schemas']['ArtifactDataFetch']
export type CodeReview = components['schemas']['ArtifactCodeReview']
export type CodeReviewDecision = components['schemas']['CodeReviewDecisionBody']
export type ShareState = components['schemas']['ShareStateResponse']
export type ShareTarget = components['schemas']['ShareTargetResponse']
export type PersonMatch = components['schemas']['ArtifactPersonMatch']

export type PageSource = { title: string } & (
  | { markdown: string; html?: never; markdown_source?: never }
  | { html: string; markdown_source: string; markdown?: never }
)

export type SpacePage = components['schemas']['PageItem']
export type SpacePageContent = components['schemas']['PageContent']

const ACCESS_REQUEST_PAGE = 100
export const VISITS_PAGE = 50

const path = (id: string) => ({ params: { path: { artifact_id: id } } })
const versionPath = (id: string, number: number) => ({
  params: { path: { artifact_id: id, number } },
})

export const KEYS = {
  detail: (id: string) => ['artifact-detail', id] as const,
  context: (id: string) => ['artifact-detail', id, 'context'] as const,
  contentsPages: (id: string) => ['artifact-detail', id, 'contents-pages'] as const,
  versions: (id: string) => ['artifact-detail', id, 'versions'] as const,
  tagCounts: ['artifact-detail', 'tag-counts'] as const,
  decisions: (id: string) => ['artifact-detail', id, 'decisions'] as const,
  comments: (id: string, filter: CommentFilter) =>
    ['artifact-detail', id, 'comments', filter] as const,
  graph: (id: string) => ['artifact-detail', id, 'graph'] as const,
  links: (id: string) => ['artifact-detail', id, 'links'] as const,
  nearby: (id: string) => ['artifact-detail', id, 'nearby'] as const,
  readerUrl: (id: string) => ['artifact-detail', id, 'reader-url'] as const,
  accessRequests: (id: string) => ['artifact-detail', id, 'access-requests'] as const,
  accessRequest: (requestId: string) => ['artifact-access-request', requestId] as const,
  reads: (id: string) => ['artifact-detail', id, 'reads'] as const,
  visits: (id: string) => ['artifact-detail', id, 'visits'] as const,
  webhooks: (id: string) => ['artifact-detail', id, 'webhooks'] as const,
  guests: (id: string) => ['artifact-detail', id, 'guests'] as const,
  data: (id: string) => ['artifact-detail', id, 'data'] as const,
  share: (id: string) => ['artifact-detail', id, 'share'] as const,
  shareGroups: ['artifact-detail', 'share-groups'] as const,
  codeReview: (id: string) => ['artifact-detail', id, 'code-review'] as const,
  watches: (id: string) => ['artifact-detail', id, 'watches'] as const,
  spaces: (id: string) => ['artifact-detail', id, 'spaces'] as const,
  spaceMembers: (id: string) => ['artifact-detail', id, 'space-members'] as const,
}

export const artifactDetailApi = (api: ApiClient) => ({
  reminderAgents: async () => {
    const result = reminderAgentList.parse(
      await unwrap(
        api.GET('/api/v1/agents', {
          params: { query: { runnable: true, view: 'picker' } },
        }),
      ),
    )
    return Array.isArray(result) ? result : result.data
  },
  pages: async (id: string, includeTrashed = false) =>
    (
      await unwrap(
        api.GET('/api/artifacts/{artifact_id}/pages', {
          params: { path: { artifact_id: id }, query: { include_trashed: includeTrashed } },
        }),
      )
    ).data,
  createPage: (id: string, body: PageSource) =>
    unwrap(api.POST('/api/artifacts/{artifact_id}/pages', { ...path(id), body })),
  readPage: (
    id: string,
    pageId: string,
    version?: number,
    offset = 0,
    representation: 'source_markdown' | 'source_html' = 'source_markdown',
  ) =>
    unwrap(
      api.GET('/api/artifacts/{artifact_id}/pages/{page_id}/content', {
        params: {
          path: { artifact_id: id, page_id: pageId },
          query: { version, offset, limit: 200000, representation },
        },
      }),
    ),
  pageVersions: async (id: string, pageId: string) =>
    (
      await unwrap(
        api.GET('/api/artifacts/{artifact_id}/pages/{page_id}/versions', {
          params: { path: { artifact_id: id, page_id: pageId } },
        }),
      )
    ).data,
  publishPage: (id: string, pageId: string, body: PageSource & { base_version: number }) =>
    unwrap(
      api.POST('/api/artifacts/{artifact_id}/pages/{page_id}/versions', {
        params: { path: { artifact_id: id, page_id: pageId } },
        body,
      }),
    ),
  trashPage: (id: string, pageId: string) =>
    unwrap(
      api.DELETE('/api/artifacts/{artifact_id}/pages/{page_id}', {
        params: { path: { artifact_id: id, page_id: pageId } },
      }),
    ),
  restorePage: (id: string, pageId: string) =>
    unwrap(
      api.POST('/api/artifacts/{artifact_id}/pages/{page_id}/restore', {
        params: { path: { artifact_id: id, page_id: pageId } },
      }),
    ),
  spaceMembers: (id: string) =>
    unwrap(api.GET('/api/artifacts/{artifact_id}/space-members', path(id))),
  spaceCuration: (id: string) =>
    unwrap(api.GET('/api/artifacts/{artifact_id}/space-curation', path(id))),
  saveSpaceCuration: (id: string, body: components['schemas']['SpaceCurationInput']) =>
    unwrap(api.PUT('/api/artifacts/{artifact_id}/space-curation', { ...path(id), body })),
  spaces: (id: string) => unwrap(api.GET('/api/artifacts/{artifact_id}/spaces', path(id))),
  setSpace: (id: string, enabled: boolean) =>
    unwrap(api.PUT('/api/artifacts/{artifact_id}/space', { ...path(id), body: { enabled } })),
  addSpaceMember: (id: string, memberId: string, place: SpacePlace = {}) =>
    unwrap(
      api.PUT('/api/artifacts/{artifact_id}/space-members/{member_id}', {
        params: { path: { artifact_id: id, member_id: memberId } },
        body: place,
      }),
    ),
  allSpaces: async (): Promise<SpaceListRow[]> => {
    const spaces: SpaceListRow[] = []
    while (spaces.length < SPACES_MAX) {
      const page = await unwrap(
        api.GET('/api/artifacts', {
          params: {
            query: {
              is_space: true,
              include_trashed: false,
              limit: SPACES_PAGE,
              offset: spaces.length,
            },
          },
        }),
      )
      const rows = (page.data ?? []).filter(Boolean)
      spaces.push(...rows)
      if (rows.length < SPACES_PAGE || spaces.length >= (page.total ?? 0)) break
    }
    return spaces
  },
  removeSpaceMember: (id: string, memberId: string) =>
    unwrap(
      api.DELETE('/api/artifacts/{artifact_id}/space-members/{member_id}', {
        params: { path: { artifact_id: id, member_id: memberId } },
      }),
    ),
  opened: async (id: string): Promise<void> => {
    await unwrap(api.POST('/api/artifacts/{artifact_id}/opened', path(id)))
  },
  detail: (id: string): Promise<ArtifactDetail> =>
    unwrap(api.GET('/api/artifacts/{artifact_id}', path(id))),
  context: (id: string, page?: string): Promise<PageContext> =>
    unwrap(
      api.GET('/api/artifacts/{artifact_id}/page-context', {
        params: { path: { artifact_id: id }, ...(page ? { query: { page_id: page } } : {}) },
      }),
    ),
  versions: (id: string): Promise<VersionsResponse> =>
    unwrap(api.GET('/api/artifacts/{artifact_id}/versions', path(id))),
  tagCounts: async (): Promise<TagCount[]> => (await unwrap(api.GET('/api/artifacts/tags'))).data,
  setTags: (id: string, body: { add?: string[]; remove?: string[] }) =>
    unwrap(api.PUT('/api/artifacts/{artifact_id}/tags', { ...path(id), body })),
  graph: (id: string): Promise<ContextGraph> =>
    unwrap(api.GET('/api/artifacts/{artifact_id}/context', path(id))),
  links: (id: string): Promise<LinksResponse> =>
    unwrap(api.GET('/api/artifacts/{artifact_id}/links', path(id))),
  nearby: (id: string, limit: number): Promise<NearbyResponse> =>
    unwrap(
      api.GET('/api/artifacts/{artifact_id}/nearby', {
        params: { path: { artifact_id: id }, query: { limit } },
      }),
    ),
  readerUrl: async (id: string): Promise<string | null> =>
    (
      await unwrap(
        api.GET('/api/artifacts', {
          params: { query: { id, limit: 1, include_trashed: false } },
        }),
      )
    ).data[0]?.url ?? null,
  addRelated: (id: string, target: string) =>
    unwrap(api.POST('/api/artifacts/{artifact_id}/related', { ...path(id), body: { target } })),
  removeRelated: async (id: string, target: string) => {
    await unwrap(
      api.DELETE('/api/artifacts/{artifact_id}/related/{target_id}', {
        params: { path: { artifact_id: id, target_id: target } },
      }),
    )
  },
  searchSpaceCandidates: async (q: string, offset = 0) => {
    const result = await unwrap(
      api.GET('/api/artifacts', {
        params: { query: { q, offset, limit: 25, include_trashed: false } },
      }),
    )
    return {
      items: result.data.map((item) => ({
        id: item.id,
        kind: 'artifact',
        name: item.title ?? 'Untitled',
        isSpace: item.is_space === true,
      })),
      total: result.total,
      nextOffset:
        result.offset + result.data.length < result.total
          ? result.offset + result.data.length
          : null,
    }
  },
  searchArtifacts: async (q: string) =>
    (
      await unwrap(
        api.GET('/api/artifacts', { params: { query: { q, limit: 25, include_trashed: false } } }),
      )
    ).data,
  accessRequests: async (id: string): Promise<AccessRequestItem[]> => {
    const all: AccessRequestItem[] = []
    for (let offset = 0; ; offset += ACCESS_REQUEST_PAGE) {
      const page = (
        await unwrap(
          api.GET('/api/artifacts/access-requests', {
            params: { query: { artifact_id: id, limit: ACCESS_REQUEST_PAGE, offset } },
          }),
        )
      ).items
      all.push(...page)
      if (page.length < ACCESS_REQUEST_PAGE) return all
    }
  },
  pendingAccessRequest: async (requestId: string): Promise<AccessRequestItem[]> =>
    (
      await unwrap(
        api.GET('/api/artifacts/access-requests', {
          params: { query: { request_id: requestId } },
        }),
      )
    ).items,
  checkSharing: (id: string, body: CheckBody) => postShareCheck(api, id, body),
  decideAccessRequest: (requestId: string, decision: 'approve' | 'decline', level?: string) =>
    decideArtifactAccess(api, requestId, decision, { level }),
  accessRequest: (requestId: string) =>
    unwrap(
      api.GET('/api/artifacts/access-requests/{request_id}', {
        params: { path: { request_id: requestId } },
      }),
    ),
  reads: (id: string): Promise<ReadsResponse> =>
    unwrap(api.GET('/api/artifacts/{artifact_id}/reads', path(id))),
  visits: (id: string): Promise<VisitsResponse> =>
    unwrap(
      api.GET('/api/artifacts/{artifact_id}/visits', {
        params: { path: { artifact_id: id }, query: { limit: VISITS_PAGE, offset: 0 } },
      }),
    ),
  transferOwnership: (id: string, newOwner: string) =>
    unwrap(
      api.POST('/api/admin/artifacts/{artifact_id}/transfer-ownership', {
        ...path(id),
        body: { new_owner_user_id: newOwner },
      }),
    ),
  guests: (id: string): Promise<ArtifactGuestsResponse> =>
    unwrap(api.GET('/api/artifacts/{artifact_id}/guests', path(id))),
  inviteGuest: (id: string, body: ArtifactGuestInvite): Promise<ArtifactGuest> =>
    unwrap(api.POST('/api/artifacts/{artifact_id}/guests', { ...path(id), body })),
  updateGuest: (id: string, guestId: string, body: ArtifactGuestUpdate): Promise<ArtifactGuest> =>
    unwrap(
      api.PATCH('/api/artifacts/{artifact_id}/guests/{guest_id}', {
        params: { path: { artifact_id: id, guest_id: guestId } },
        body,
      }),
    ),
  removeGuest: (id: string, guestId: string) =>
    unwrap(
      api.DELETE('/api/artifacts/{artifact_id}/guests/{guest_id}', {
        params: { path: { artifact_id: id, guest_id: guestId } },
      }),
    ),
  webhooks: async (id: string): Promise<Webhook[]> =>
    (await unwrap(api.GET('/api/artifacts/{artifact_id}/webhooks', path(id)))).data,
  createWebhook: (id: string, body: WebhookCreate): Promise<Webhook> =>
    unwrap(api.POST('/api/artifacts/{artifact_id}/webhooks', { ...path(id), body })),
  deleteWebhook: (id: string, webhookId: string) =>
    unwrap(
      api.DELETE('/api/artifacts/{artifact_id}/webhooks/{webhook_id}', {
        params: { path: { artifact_id: id, webhook_id: webhookId } },
      }),
    ),
  testWebhook: (id: string, webhookId: string): Promise<DeliveryTestResult> =>
    unwrap(
      api.POST('/api/artifacts/{artifact_id}/webhooks/{webhook_id}/test', {
        params: { path: { artifact_id: id, webhook_id: webhookId } },
      }),
    ),
  testWebhookUrl: (id: string, url: string, authHeader: AuthHeader | null) =>
    unwrap(
      api.POST('/api/artifacts/{artifact_id}/webhooks/test-url', {
        ...path(id),
        body: { url, auth_header: authHeader },
      }),
    ),
  watches: async (id: string): Promise<ArtifactWatch[]> =>
    (await unwrap(api.GET('/api/artifacts/{artifact_id}/watches', path(id)))).data,
  unwatch: (id: string, watchId: string) =>
    unwrap(
      api.DELETE('/api/artifacts/{artifact_id}/watches/{watch_id}', {
        params: { path: { artifact_id: id, watch_id: watchId } },
      }),
    ),
  testChannel: (channelId: string): Promise<DeliveryTestResult> =>
    unwrap(
      api.POST('/api/me/artifact-watch-channels/{channel_id}/test', {
        params: { path: { channel_id: channelId } },
      }),
    ),
  saveDataSettings: (id: string, body: DataSettingsUpdate): Promise<DataSettings> =>
    unwrap(api.PUT('/api/artifacts/{artifact_id}/data-settings', { ...path(id), body })),
  data: (id: string): Promise<DataManifest> =>
    unwrap(api.GET('/api/artifacts/{artifact_id}/data', path(id))),
  refreshData: (id: string) =>
    unwrap(api.POST('/api/artifacts/{artifact_id}/data/refresh', path(id))),
  codeReview: (id: string): Promise<CodeReview> =>
    unwrap(api.GET('/api/artifacts/{artifact_id}/code-review', path(id))),
  rerunCodeReview: (id: string): Promise<CodeReview> =>
    unwrap(api.POST('/api/artifacts/{artifact_id}/code-review/rerun', { ...path(id), body: null })),
  decideCodeReview: (id: string, body: CodeReviewDecision): Promise<CodeReview> =>
    unwrap(api.POST('/api/admin/artifacts/{artifact_id}/code-review', { ...path(id), body })),
  shareState: (id: string): Promise<ShareState> =>
    unwrap(
      api.GET('/api/sharing/{resource_type}/{resource_id}', {
        params: { path: { resource_type: 'artifact', resource_id: id } },
      }),
    ),
  shareGroups: (): Promise<ShareTarget[]> => unwrap(api.GET('/api/sharing/groups')),
  setSharing: (id: string, body: components['schemas']['SetSharesRequest']) =>
    unwrap(
      api.PUT('/api/sharing/{resource_type}/{resource_id}', {
        params: { path: { resource_type: 'artifact', resource_id: id } },
        body,
      }),
    ),
  removeGroup: (id: string, groupId: string) =>
    unwrap(
      api.PUT('/api/sharing/{resource_type}/{resource_id}', {
        params: { path: { resource_type: 'artifact', resource_id: id } },
        body: { remove_group_ids: [groupId], confirm_broad_share: false },
      }),
    ),
  searchPeople: async (q: string): Promise<PersonMatch[]> =>
    (await unwrap(api.GET('/api/artifacts/people', { params: { query: { q, limit: 10 } } }))).data,
  setVisibility: (
    id: string,
    visibility: 'instance' | 'public',
    password?: string,
    endsAt?: string | null,
  ) =>
    unwrap(
      api.PUT('/api/artifacts/{artifact_id}/visibility', {
        ...path(id),
        body: {
          visibility,
          ...(password ? { password } : {}),
          ...(endsAt !== undefined ? { ends_at: endsAt } : {}),
        },
      }),
    ),
  updateSettings: (id: string, body: SettingsUpdate) =>
    unwrap(api.PATCH('/api/artifacts/{artifact_id}', { ...path(id), body })),
  rename: (id: string, title: string) =>
    unwrap(api.PATCH('/api/artifacts/{artifact_id}', { ...path(id), body: { title } })),
  restore: (id: string) => unwrap(api.POST('/api/artifacts/{artifact_id}/restore', path(id))),
  trash: async (id: string) => {
    await unwrap(api.DELETE('/api/artifacts/{artifact_id}', path(id)))
  },
  purge: async (id: string) => {
    await unwrap(api.DELETE('/api/artifacts/{artifact_id}/purge', path(id)))
  },
  rotateLink: (id: string) =>
    irreversible(api.POST('/api/artifacts/{artifact_id}/rotate-link', path(id))),
  setPassword: (id: string, password: string) =>
    unwrap(api.PUT('/api/artifacts/{artifact_id}/password', { ...path(id), body: { password } })),
  clearPassword: async (id: string) => {
    await unwrap(api.DELETE('/api/artifacts/{artifact_id}/password', path(id)))
  },
  makeCurrent: (id: string, number: number) =>
    unwrap(
      api.PUT('/api/artifacts/{artifact_id}/head', {
        ...path(id),
        body: { mode: 'pinned', number },
      }),
    ),
  deleteVersion: async (id: string, number: number) => {
    await unwrap(
      api.DELETE('/api/artifacts/{artifact_id}/versions/{number}', versionPath(id, number)),
    )
  },
  saveSummary: (
    id: string,
    number: number,
    body: { summary?: string | null; keywords?: string[]; suggestion_token?: string | null },
  ) =>
    unwrap(
      api.PATCH('/api/artifacts/{artifact_id}/versions/{number}/summary', {
        ...versionPath(id, number),
        body,
      }),
    ),
  suggestSummary: (id: string, number: number) =>
    unwrap(
      api.POST(
        '/api/artifacts/{artifact_id}/versions/{number}/summary/suggest',
        versionPath(id, number),
      ),
    ),
  diff: (id: string, from: number, to: number): Promise<DiffJson> =>
    unwrap(
      api.GET('/api/artifacts/{artifact_id}/diff/{spec}', {
        params: { path: { artifact_id: id, spec: `${from}..${to}` }, query: { fmt: 'json' } },
      }),
    ),
  embedCodes: (id: string, versions: number[]) =>
    unwrap(
      api.POST('/api/artifacts/{artifact_id}/embed-codes', {
        params: { path: { artifact_id: id } },
        body: { versions, purpose: 'embed' },
      }),
    ),
  comments: (id: string, filter: CommentFilter): Promise<CommentsResponse> =>
    unwrap(
      api.GET('/api/artifacts/{artifact_id}/comments', {
        params: {
          path: { artifact_id: id },
          query: filter === 'all' ? {} : { status: filter },
        },
      }),
    ),
  setCommentStatus: (
    id: string,
    threadId: string,
    body: { status: CommentStatus; addressed_in_version?: number },
  ) =>
    unwrap(
      api.PATCH('/api/artifacts/{artifact_id}/comments/{thread_id}', {
        params: { path: { artifact_id: id, thread_id: threadId } },
        body,
      }),
    ),
  reactToComment: (
    id: string,
    threadId: string,
    body: { comment_id: string; reaction: 'up' | 'down' | 'heart' | null },
  ): Promise<CommentThread> =>
    unwrap(
      api.PUT('/api/artifacts/{artifact_id}/comments/{thread_id}/reactions', {
        params: { path: { artifact_id: id, thread_id: threadId } },
        body,
      }),
    ),
  postComment: (id: string, body: { body: string; title?: string; version?: number }) =>
    unwrap(api.POST('/api/artifacts/{artifact_id}/comments', { ...path(id), body })),
  decisions: (id: string): Promise<DecisionsResponse> =>
    unwrap(api.GET('/api/artifacts/{artifact_id}/decisions', path(id))),
  decision: (id: string, decisionId: string): Promise<Decision> =>
    unwrap(
      api.GET('/api/artifacts/{artifact_id}/decisions/{decision_id}', {
        params: { path: { artifact_id: id, decision_id: decisionId } },
      }),
    ),
  createDecision: (id: string, body: DecisionCreate) =>
    unwrap(api.POST('/api/artifacts/{artifact_id}/decisions', { ...path(id), body })),
  updateDecision: (id: string, decisionId: string, body: DecisionUpdate) =>
    unwrap(
      api.PATCH('/api/artifacts/{artifact_id}/decisions/{decision_id}', {
        params: { path: { artifact_id: id, decision_id: decisionId } },
        body,
      }),
    ),
  deleteDecision: async (id: string, decisionId: string) => {
    await unwrap(
      api.DELETE('/api/artifacts/{artifact_id}/decisions/{decision_id}', {
        params: { path: { artifact_id: id, decision_id: decisionId } },
      }),
    )
  },
  suggestDecisions: (id: string, number: number) =>
    unwrap(
      api.POST(
        '/api/artifacts/{artifact_id}/versions/{number}/decision-suggestions',
        versionPath(id, number),
      ),
    ),
  openEditor: (id: string, pageId?: string) =>
    unwrap(
      api.POST('/api/artifacts/working-copies', {
        body: { artifact_id: id, ...(pageId ? { page_id: pageId } : {}) },
      }),
    ),
})

export type ArtifactDetailApi = ReturnType<typeof artifactDetailApi>
