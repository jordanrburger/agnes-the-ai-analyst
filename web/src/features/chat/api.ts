import { z } from 'zod'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import type { components, paths } from '../../api/schema'
import type { UploadRow } from './attachments'
import type { BadAnswerReason } from './badAnswer'
import type { Citation, CitationOutcome } from './citation'
import type { CreatedSession, HistoryMessage } from './model'
import type { SkillsCatalog } from './slashCommands'
import type { OpenSocket, Ticket } from './stream'

export type SessionRow = components['schemas']['ChatSessionRow']
type DocumentQueryBody =
  paths['/api/collections/{collection_id}/exhaustive-query']['post']['requestBody']['content']['application/json']
export type ModelOption = components['schemas']['ChatModelChoiceOption']
export type ModelSelection = Pick<ModelOption, 'model' | 'provider'>
export type ModelChoices = components['schemas']['ChatModelChoices']
export type TurnStatus = components['schemas']['TurnStatusResponse']
export type TurnCancel = components['schemas']['TurnCancelResponse']
export type ThreadView = components['schemas']['ThreadOut']
export type SessionFiles = components['schemas']['SessionFilesResponse']
export type SessionFile = components['schemas']['SessionFileEntry']
export type FilePreview = components['schemas']['SessionFilePreview']
export type SavedFile = components['schemas']['SaveArtefactResponse']
export type PublishedFile = components['schemas']['ArtifactOut']
export type PublishBody = Omit<components['schemas']['PublishSessionFileBody'], 'path'>
export type RailConversation = components['schemas']['RailConversationOut']
export type MemoryRow = components['schemas']['MemoryRow']
export type JourneySample = components['schemas']['WebJourneySampleIn']

export type AdminChangeView = components['schemas']['AdminChangeView']
export type AdminChangeDecision = components['schemas']['AdminChangeDecisionResponse']
export type OutsideContent = components['schemas']['OutsideContentState']
export type OutsideContentCleared = components['schemas']['OutsideContentCleared']
export type BubbleReactions = components['schemas']['BubbleReactions']

export interface HistoryPage {
  messages: HistoryMessage[]
  nextCursor: string | null
}

export const OLDER_PAGE_SIZE = 50
const EXPORT_PAGE_SIZE = 200

const OwnershipSchema = z
  .object({
    owner_name: z.string().nullish(),
    owner_active: z.boolean().nullish(),
    via_groups: z.array(z.union([z.string(), z.object({ name: z.string() })])).nullish(),
    via_everyone: z.boolean().nullish(),
  })
  .nullish()

const PickerAgentSchema = z.object({
  id: z.string(),
  name: z.string().nullish(),
  slug: z.string().nullish(),
  role: z.string().nullish(),
  greeting: z.string().nullish(),
  status: z.string().nullish(),
  is_default: z.boolean().nullish(),
  mine: z.boolean().nullish(),
  voice_enabled: z.boolean().nullish(),
  model: z.string().nullish(),
  owner_name: z.string().nullish(),
  ownership: OwnershipSchema,
  card: z.object({ ownership: OwnershipSchema }).nullish(),
})

const AgentToolsSchema = z.object({ tools_unavailable: z.array(z.unknown()).nullish() })

export const unavailableToolCount = (agent: unknown): number => {
  const parsed = AgentToolsSchema.safeParse(agent)
  return parsed.success ? (parsed.data.tools_unavailable ?? []).length : 0
}

const PickerSchema = z.union([
  z.object({ data: z.array(PickerAgentSchema) }),
  z.array(PickerAgentSchema),
])

export type PickerAgent = z.infer<typeof PickerAgentSchema>

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

export const errorCode = (error: unknown): string => {
  if (!(error instanceof ApiError) || !isRecord(error.detail)) return ''
  const body = error.detail
  const detail = body.detail
  if (isRecord(detail)) {
    if (typeof detail.kind === 'string') return detail.kind
    if (typeof detail.code === 'string') return detail.code
    if (typeof detail.error === 'string') return detail.error
  }
  if (typeof body.error === 'string') return body.error
  return typeof detail === 'string' && !/\s/.test(detail) ? detail : ''
}

export const errorStatus = (error: unknown): number =>
  error instanceof ApiError ? error.status : 0

const call = async <T>(
  p: Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<T> => {
  const { data, error, response } = await p
  if (error !== undefined || !response.ok || data === undefined) {
    throw new ApiError(`HTTP ${response.status}`, response.status, [], error)
  }
  return data
}

const pageOf = (body: HistoryMessage[] | components['schemas']['MessagesPage']): HistoryPage =>
  Array.isArray(body)
    ? { messages: body, nextCursor: null }
    : { messages: body.messages, nextCursor: body.next_cursor ?? null }

export const readsNewestFirst = (row: SessionRow | undefined) =>
  row?.agent_thread === 'main' || row?.agent_thread === 'topic'

export const chatApi = (api: ApiClient) => {
  const path = (chatId: string) => ({ chat_id: chatId })
  return {
    privateDocumentQuery: (
      chatId: string,
      collectionId: string,
      body: DocumentQueryBody,
      signal: AbortSignal,
    ) =>
      call(
        api.POST('/api/collections/{collection_id}/exhaustive-query', {
          params: { path: { collection_id: collectionId } },
          body,
          headers: { 'X-Agnes-Private-Chat': chatId },
          cache: 'no-store',
          signal,
        }),
      ),
    messages: async (chatId: string, newestFirst = false): Promise<HistoryPage> =>
      pageOf(
        await call(
          api.GET('/api/chat/sessions/{chat_id}/messages', {
            params: {
              path: path(chatId),
              query: newestFirst ? { direction: 'backward', limit: OLDER_PAGE_SIZE } : undefined,
            },
          }),
        ),
      ),
    adminChanges: async (chatId: string): Promise<AdminChangeView[]> =>
      (
        await call(
          api.GET('/api/chat/sessions/{chat_id}/admin-changes', { params: { path: path(chatId) } }),
        )
      ).changes,
    decideAdminChange: (
      id: string,
      decision: 'run' | 'decline',
      digest: string,
    ): Promise<AdminChangeDecision> =>
      call(
        api.POST('/api/chat/admin-changes/{change_id}/decision', {
          params: { path: { change_id: id } },
          body: { decision, digest },
        }),
      ),
    outsideContent: (chatId: string): Promise<OutsideContent> =>
      call(
        api.GET('/api/chat/sessions/{chat_id}/outside-content', { params: { path: path(chatId) } }),
      ),
    clearOutsideContent: (chatId: string, seenUpTo?: string): Promise<OutsideContentCleared> =>
      call(
        api.POST('/api/chat/sessions/{chat_id}/outside-content/clear', {
          params: { path: path(chatId) },
          body: seenUpTo ? { seen_up_to: seenUpTo } : {},
        }),
      ),
    myAdminChanges: async (before?: string): Promise<AdminChangeView[]> =>
      (
        await call(
          api.GET('/api/me/admin-changes', {
            params: { query: before ? { before } : {} },
          }),
        )
      ).changes,
    older: async (chatId: string, cursor: string): Promise<HistoryPage> =>
      pageOf(
        await call(
          api.GET('/api/chat/sessions/{chat_id}/messages', {
            params: {
              path: path(chatId),
              query: { direction: 'backward', limit: OLDER_PAGE_SIZE, cursor },
            },
          }),
        ),
      ),
    forward: async (chatId: string, cursor: string | null): Promise<HistoryPage> =>
      pageOf(
        await call(
          api.GET('/api/chat/sessions/{chat_id}/messages', {
            params: {
              path: path(chatId),
              query: { limit: EXPORT_PAGE_SIZE, ...(cursor ? { cursor } : {}) },
            },
          }),
        ),
      ),
    after: async (chatId: string, afterId: string | null): Promise<HistoryMessage[]> =>
      pageOf(
        await call(
          api.GET('/api/chat/sessions/{chat_id}/messages', {
            params: { path: path(chatId), query: afterId ? { after_id: afterId } : undefined },
          }),
        ),
      ).messages,
    sessions: async (): Promise<SessionRow[]> => {
      const body = await call(
        api.GET('/api/chat/sessions', {
          params: {
            query: document.documentElement.dataset.look === 'next' ? { collapse: true } : {},
          },
        }),
      )
      return Array.isArray(body) ? body : body.sessions
    },
    create: (agentSlug?: string, memoryOff = false): Promise<CreatedSession> =>
      call(
        api.POST('/api/chat/sessions', {
          body: {
            surface: 'web',
            memory_off: memoryOff,
            ...(agentSlug ? { agent_slug: agentSlug } : {}),
          },
        }),
      ),
    createDiscuss: (artifact: string, ask: boolean): Promise<CreatedSession> =>
      call(
        api.POST('/api/chat/sessions', {
          body: {
            surface: 'web',
            memory_off: false,
            profile: 'artifact-discuss',
            profile_context: ask ? { artifact_id: artifact, ask: true } : { artifact_id: artifact },
          },
        }),
      ),
    createDataAppDiscuss: (slug: string): Promise<CreatedSession> =>
      call(
        api.POST('/api/chat/sessions', {
          body: {
            surface: 'web',
            memory_off: false,
            profile: 'data-app-discuss',
            profile_context: { data_app_slug: slug },
          },
        }),
      ),
    createDataAppAsk: (
      slug: string,
      tab: string | null,
      question?: string,
    ): Promise<CreatedSession> =>
      call(
        api.POST('/api/chat/sessions', {
          body: {
            surface: 'web',
            memory_off: false,
            profile: 'data-app-ask',
            profile_context: {
              data_app_slug: slug,
              ...(tab ? { tab_id: tab } : {}),
              ...(question ? { question: question.slice(0, 2000) } : {}),
            },
          },
        }),
      ),
    createWorkflowDesigner: (artifact: string): Promise<CreatedSession> =>
      call(
        api.POST('/api/chat/sessions', {
          body: {
            surface: 'web',
            memory_off: false,
            profile: 'workflow-designer',
            profile_context: { artifact_id: artifact },
          },
        }),
      ),
    workflowSessions: async (artifact: string): Promise<SessionRow[]> => {
      const body = await call(
        api.GET('/api/chat/sessions', {
          params: { query: { profile: 'workflow-designer', subject: artifact } },
        }),
      )
      return Array.isArray(body) ? body : body.sessions
    },
    createForAction: (
      action_preview: components['schemas']['ActionPreviewRef'],
    ): Promise<CreatedSession> =>
      call(
        api.POST('/api/chat/sessions', {
          body: { surface: 'web', memory_off: false, action_preview },
        }),
      ),
    appAskSessions: async (slug: string): Promise<SessionRow[]> => {
      const body = await call(
        api.GET('/api/chat/sessions', {
          params: { query: { profile: 'data-app-ask', subject: slug } },
        }),
      )
      return Array.isArray(body) ? body : body.sessions
    },
    appAskSession: async (slug: string, chat: string): Promise<SessionRow | null> => {
      const body = await call(
        api.GET('/api/chat/sessions', {
          params: { query: { profile: 'data-app-ask', subject: slug, chat } },
        }),
      )
      return (Array.isArray(body) ? body : body.sessions)[0] ?? null
    },
    discussSessions: async (artifact: string): Promise<SessionRow[]> => {
      const body = await call(
        api.GET('/api/chat/sessions', {
          params: { query: { profile: 'artifact-discuss', subject: artifact } },
        }),
      )
      return Array.isArray(body) ? body : body.sessions
    },
    openInFullChat: (chatId: string) =>
      call(
        api.POST('/api/chat/sessions/{chat_id}/open-in-full-chat', {
          params: { path: path(chatId) },
        }),
      ),
    acceptNextAction: async (
      chatId: string,
      body: components['schemas']['NextActionAcceptBody'],
    ): Promise<void> => {
      await call(
        api.POST('/api/chat/sessions/{chat_id}/next-actions/accept', {
          params: { path: path(chatId) },
          body,
        }),
      )
    },
    ticket: async (chatId: string, turnIds: readonly string[] = []): Promise<Ticket> => {
      const t = await call(
        api.POST('/api/chat/sessions/{chat_id}/ticket', {
          params: {
            path: path(chatId),
            header: turnIds.length > 0 ? { 'X-Turn-Ids': turnIds.join(',') } : undefined,
          },
        }),
      )
      return { wsUrl: t.ws_url, turnInFlight: t.turn_in_flight, turnStatus: t.turn_status }
    },
    cancel: (chatId: string, turnIds: readonly string[]): Promise<TurnCancel> =>
      call(
        api.POST('/api/chat/sessions/{chat_id}/turns/cancel', {
          params: { path: path(chatId) },
          body: { turn_ids: [...turnIds] },
        }),
      ),
    status: (chatId: string, turnIds: readonly string[]): Promise<TurnStatus> =>
      call(
        api.GET('/api/chat/sessions/{chat_id}/status', {
          params: {
            path: path(chatId),
            query: turnIds.length > 0 ? { turn_ids: turnIds.slice(0, 20).join(',') } : undefined,
          },
        }),
      ),
    continueWithoutPlugins: async (chatId: string): Promise<void> => {
      await call(
        api.POST('/api/chat/sessions/{chat_id}/continue-without-plugins', {
          params: { path: path(chatId) },
        }),
      )
    },
    prepare: async (chatId: string): Promise<void> => {
      await call(
        api.POST('/api/chat/sessions/{chat_id}/prepare', { params: { path: path(chatId) } }),
      )
    },
    feedback: async (
      chatId: string,
      turnId: string,
      verdict: 'up' | 'down',
      comment?: string,
      reasons: readonly BadAnswerReason[] = [],
    ): Promise<void> => {
      await call(
        api.POST('/api/chat/sessions/{chat_id}/feedback', {
          params: { path: path(chatId) },
          body: {
            turn_id: turnId,
            verdict,
            ...(comment ? { comment } : {}),
            ...(reasons.length > 0 ? { reasons: [...reasons] } : {}),
          },
        }),
      )
    },
    reactions: (chatId: string): Promise<BubbleReactions> =>
      call(api.GET('/api/chat/sessions/{chat_id}/reactions', { params: { path: path(chatId) } })),
    setReaction: async (
      chatId: string,
      reaction: { turnId: string; anchor: string; emoji: string | null; excerpt: string },
    ): Promise<void> => {
      await call(
        api.PUT('/api/chat/sessions/{chat_id}/reactions', {
          params: { path: path(chatId) },
          body: {
            turn_id: reaction.turnId,
            anchor: reaction.anchor,
            emoji: reaction.emoji,
            excerpt: reaction.excerpt,
          },
        }),
      )
    },
    reportWrongAnswer: async (question: string, comment: string): Promise<void> => {
      await call(api.POST('/api/semantic-feedback', { body: { question, comment } }))
    },
    models: (): Promise<ModelChoices> => call(api.GET('/api/chat/models')),
    setModel: async (chatId: string, selection: ModelSelection | null): Promise<void> => {
      await call(
        api.PUT('/api/chat/sessions/{chat_id}/model', {
          params: { path: path(chatId) },
          body: { model: selection?.model ?? null, model_provider: selection?.provider ?? null },
        }),
      )
    },
    rename: async (chatId: string, title: string): Promise<void> => {
      await call(
        api.PUT('/api/chat/sessions/{chat_id}/title', {
          params: { path: path(chatId) },
          body: { title },
        }),
      )
    },
    topic: (sessionId: string): Promise<ThreadView> =>
      call(
        api.GET('/api/v1/agent-threads/{session_id}', {
          params: { path: { session_id: sessionId } },
        }),
      ),
    patchTopic: (
      sessionId: string,
      body: { title?: string; closed?: boolean },
    ): Promise<ThreadView> =>
      call(
        api.PATCH('/api/v1/agent-threads/{session_id}', {
          params: { path: { session_id: sessionId } },
          body,
        }),
      ),
    files: (chatId: string): Promise<SessionFiles> =>
      call(api.GET('/api/chat/sessions/{chat_id}/files', { params: { path: path(chatId) } })),
    filePreview: (chatId: string, filePath: string): Promise<FilePreview> =>
      call(
        api.GET('/api/chat/sessions/{chat_id}/files/preview', {
          params: { path: path(chatId), query: { path: filePath } },
        }),
      ),
    saveFile: (chatId: string, filePath: string): Promise<SavedFile> =>
      call(
        api.POST('/api/chat/sessions/{chat_id}/files/save-artefact', {
          params: { path: path(chatId) },
          body: { path: filePath },
        }),
      ),
    publishFile: (chatId: string, filePath: string, body: PublishBody): Promise<PublishedFile> =>
      call(
        api.POST('/api/chat/sessions/{chat_id}/files/publish', {
          params: { path: path(chatId) },
          body: { ...body, path: filePath },
        }),
      ),
    citation: async (kind: string, ref: string): Promise<CitationOutcome> => {
      const { data, error, response } = await api.GET('/api/chat/citation', {
        params: { query: { kind, ref } },
      })
      if (response.status === 403) {
        return {
          kind: 'denied',
          detail: isRecord(error) && typeof error.detail === 'string' ? error.detail : '',
        }
      }
      const citation: Citation | undefined = data
      if (!response.ok || citation === undefined) {
        throw new ApiError(
          `${response.status} ${response.statusText}`.trim(),
          response.status,
          [],
          error,
        )
      }
      return { kind: 'found', citation }
    },
    previewGrant: async (slug: string): Promise<void> => {
      const { error, response } = await api.POST('/api/data-apps/{slug}/preview-grant', {
        params: { path: { slug } },
      })
      if (error !== undefined || !response.ok) {
        throw new ApiError(
          `${response.status} ${response.statusText}`.trim(),
          response.status,
          [],
          error,
        )
      }
    },
    uploads: (): Promise<UploadRow[]> => call(api.GET('/api/chat/uploads')),
    skills: (): Promise<SkillsCatalog> => call(api.GET('/api/chat/skills')),
    rail: (): Promise<RailConversation[]> => call(api.GET('/api/v1/agent-conversations')),
    agentRuns: (agentRef: string, sessionId: string | null) =>
      call(
        api.GET('/api/chat/agents/{agent_ref}/runs', {
          params: {
            path: { agent_ref: agentRef },
            query: sessionId ? { session_id: sessionId } : undefined,
          },
        }),
      ),
    runCard: (agentRef: string, runId: string) =>
      call(
        api.GET('/api/chat/agents/{agent_ref}/runs/{run_id}', {
          params: { path: { agent_ref: agentRef, run_id: runId } },
        }),
      ),
    agentConversations: (agentRef: string) =>
      call(
        api.GET('/api/chat/agents/{agent_ref}/conversations', {
          params: { path: { agent_ref: agentRef } },
        }),
      ),
    ensureMainConversation: (agentRef: string) =>
      call(
        api.POST('/api/v1/agents/{agent_id}/conversation', {
          params: { path: { agent_id: agentRef } },
        }),
      ),
    runConversation: (agentRef: string, runId: string) =>
      call(
        api.GET('/api/chat/agents/{agent_ref}/runs/{run_id}/conversation', {
          params: { path: { agent_ref: agentRef, run_id: runId } },
        }),
      ),
    cancelRun: (runId: string) =>
      call(api.POST('/api/v1/agent-runs/{run_id}/cancel', { params: { path: { run_id: runId } } })),
    runNow: (slug: string, scheduleId: string) =>
      call(
        api.POST('/api/v1/agents/{slug}/schedules/{schedule_id}/runs', {
          params: { path: { slug, schedule_id: scheduleId } },
        }),
      ),
    answerQuestion: (questionId: string, text: string) =>
      call(
        api.POST('/api/v1/agent-questions/{question_id}/answer', {
          params: { path: { question_id: questionId } },
          body: { text },
        }),
      ),
    undoStanding: (agentId: string, revisionId: string) =>
      call(
        api.POST('/api/v1/agents/{agent_id}/standing-instruction-revisions/{revision_id}/undo', {
          params: { path: { agent_id: agentId, revision_id: revisionId } },
        }),
      ),
    editStanding: (
      agentId: string,
      instructionId: string,
      body: components['schemas']['InstructionEditBody'],
    ) =>
      call(
        api.PATCH('/api/v1/agents/{agent_id}/standing-instructions/{instruction_id}', {
          params: { path: { agent_id: agentId, instruction_id: instructionId } },
          body,
        }),
      ),
    memories: async (agentId: string): Promise<MemoryRow[]> =>
      (
        await call(
          api.GET('/api/v1/agents/{agent_id}/memories', {
            params: { path: { agent_id: agentId } },
          }),
        )
      ).data,
    memoryAction: (agentId: string, memoryId: string, action: string, content?: string) =>
      call(
        api.PATCH('/api/v1/agents/{agent_id}/memories/{memory_id}', {
          params: { path: { agent_id: agentId, memory_id: memoryId } },
          body: { action, ...(content !== undefined ? { content } : {}) },
        }),
      ),
    promotionDraft: (agentId: string, memoryId: string, content?: string) =>
      call(
        api.POST('/api/v1/agents/{agent_id}/memories/{memory_id}/promotion-draft', {
          params: { path: { agent_id: agentId, memory_id: memoryId } },
          body: content === undefined ? undefined : { content },
        }),
      ),
    deleteMemory: async (agentId: string, memoryId: string, keepalive = false): Promise<void> => {
      const { response } = await api.DELETE('/api/v1/agents/{agent_id}/memories/{memory_id}', {
        params: { path: { agent_id: agentId, memory_id: memoryId } },
        keepalive,
      })
      if (!response.ok && response.status !== 404)
        throw new ApiError(`${response.status} ${response.statusText}`, response.status)
    },
    questionOffer: async (chatId: string): Promise<QuestionOffer | null> =>
      (
        await call(
          api.GET('/api/chat/{chat_id}/question-offer', { params: { path: { chat_id: chatId } } }),
        )
      ).offer ?? null,
    askQuestionOffer: async (chatId: string, turnId: string): Promise<QuestionOffer | null> =>
      (
        await call(
          api.POST('/api/chat/{chat_id}/question-offer', {
            params: { path: { chat_id: chatId } },
            body: { turn_id: turnId },
          }),
        )
      ).offer ?? null,
    answerQuestionOffer: async (askId: string, answer: string): Promise<QuestionOffer | null> =>
      (
        await call(
          api.POST('/api/question-offers/{ask_id}/answer', {
            params: { path: { ask_id: askId } },
            body: { answer },
          }),
        )
      ).offer ?? null,
    declineQuestionOffer: async (askId: string): Promise<QuestionOffer | null> =>
      (
        await call(
          api.POST('/api/question-offers/{ask_id}/not-me', { params: { path: { ask_id: askId } } }),
        )
      ).offer ?? null,
    stopQuestionOffers: async (): Promise<void> => {
      await call(
        api.PUT('/api/me/preferences/question-offers', { body: { question_offers: false } }),
      )
    },
    agents: async (): Promise<PickerAgent[]> => {
      const body: unknown = await call(
        api.GET('/api/v1/agents', { params: { query: { runnable: true, view: 'picker' } } }),
      )
      const parsed = PickerSchema.safeParse(body)
      if (!parsed.success) return []
      return Array.isArray(parsed.data) ? parsed.data : parsed.data.data
    },
    journeys: async (samples: JourneySample[], keepalive = false): Promise<number> => {
      const { response } = await api.POST('/api/telemetry/web-journeys', {
        body: { samples },
        ...(keepalive ? { keepalive: true } : {}),
      })
      return response.status
    },
  }
}

export type QuestionOffer = components['schemas']['QuestionOfferOut']

export type ChatApi = ReturnType<typeof chatApi>

export const browserSocket: OpenSocket = (path, handlers) => {
  const proto = window.location.protocol === 'https:' ? 'wss' : 'ws'
  const ws = new WebSocket(`${proto}://${window.location.host}${path}`)
  ws.addEventListener('open', () => handlers.onOpen())
  ws.addEventListener('message', (event) => {
    if (typeof event.data === 'string') handlers.onMessage(event.data)
  })
  ws.addEventListener('close', (event) => handlers.onClose(event.code, event.reason))
  return {
    isOpen: () => ws.readyState === WebSocket.OPEN,
    send: (data) => ws.send(data),
    close: () => ws.close(),
  }
}
