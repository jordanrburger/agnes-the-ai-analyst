import { z } from 'zod'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import { formBody } from '../store-upload/api'

export type Guardrails = components['schemas']['GuardrailThresholds']
export type EntityMarkdown = components['schemas']['EntityMarkdownResponse']
export type CreateFromMarkdown = components['schemas']['CreateFromMarkdownBody']
export type UpdateFromMarkdown = components['schemas']['UpdateFromMarkdownBody']
export type CreateFromComponents = components['schemas']['CreateFromComponentsBody']
export type MarkdownPayload = Omit<CreateFromMarkdown, 'access' | 'dry_run' | 'include_llm'> &
  Partial<Pick<CreateFromMarkdown, 'access'>>
export type ComponentsPayload = Omit<CreateFromComponents, 'access' | 'dry_run'> &
  Partial<Pick<CreateFromComponents, 'access'>>
export type StoreEntity = components['schemas']['StoreEntityResponse']
export type StoreEntitySummary = components['schemas']['StoreEntityListResponse']['items'][number]
export type ShareTarget = components['schemas']['ShareTargetResponse']

const issueSchema = z.looseObject({
  hint: z.string().nullish(),
  code: z.string().nullish(),
})

const inlineCheckSchema = z.looseObject({
  status: z.string().nullish(),
  issues: z.array(issueSchema).nullish(),
})

const lintSchema = z.looseObject({
  findings: z
    .array(
      z.looseObject({
        severity: z.string().nullish(),
        message: z.string().nullish(),
        doc_url: z.string().nullish(),
      }),
    )
    .nullish(),
})

const verdictSchema = z.looseObject({
  blocked_by: z.array(z.string()).nullish(),
  summary: z.string().nullish(),
  findings: z
    .array(z.looseObject({ explanation: z.string().nullish(), fix_hint: z.string().nullish() }))
    .nullish(),
  content_quality: z.looseObject({ issues: z.array(z.unknown()).nullish() }).nullish(),
})

const markdownDryRunSchema = z.looseObject({
  inline: z.record(z.string(), inlineCheckSchema.nullish()).nullish(),
  lint: lintSchema.nullish(),
  guardrails_active: z.boolean().nullish(),
  llm_safe: z.boolean().nullish(),
  llm_error: z.boolean().nullish(),
  llm_findings: verdictSchema.nullish(),
  verdict_token: z.string().nullish(),
})

export type MarkdownDryRun = z.infer<typeof markdownDryRunSchema>
export type Verdict = z.infer<typeof verdictSchema>

const componentSchema = z.looseObject({
  type: z.string().nullish(),
  name: z.string().nullish(),
  ok: z.boolean().nullish(),
  issues: z.array(z.unknown()).nullish(),
})

const previewSchema = z.looseObject({
  name: z.string().nullish(),
  description: z.string().nullish(),
  components: z.array(componentSchema).nullish(),
  field_issues: z.array(z.looseObject({ field: z.string(), message: z.string() })).nullish(),
})

export type BundlePreview = z.infer<typeof previewSchema>
export type BundleComponent = z.infer<typeof componentSchema>

const createdSchema = z.looseObject({
  id: z.string(),
  type: z.string().nullish(),
  visibility_status: z.string().nullish(),
})

export type Created = z.infer<typeof createdSchema>

const statusSchema = z.looseObject({
  visibility_status: z.string().nullish(),
  hint: z.string().nullish(),
  submission: z
    .looseObject({ status: z.string().nullish(), summary: z.string().nullish() })
    .nullish(),
})

export type EntityStatus = z.infer<typeof statusSchema>

const turnSchema = z.looseObject({
  reply: z.string().nullish(),
  patch: z.record(z.string(), z.unknown()).nullish(),
  engine: z.string().nullish(),
})

export type TurnReply = z.infer<typeof turnSchema>

const previewAgentSchema = z.looseObject({ slug: z.string() })
const previewSessionSchema = z.looseObject({ id: z.string() })
export type TurnBody = components['schemas']['EntityTurnRequest']

export function skillBuilderApi(api: ApiClient) {
  const dryRunMarkdown = async (
    body: MarkdownPayload,
    includeLlm: boolean,
  ): Promise<MarkdownDryRun> => {
    const raw: unknown = await unwrap(
      api.POST('/api/store/entities/from-markdown', {
        body: { access: 'everyone', ...body, dry_run: true, include_llm: includeLlm },
      }),
    )
    return markdownDryRunSchema.parse(raw)
  }
  return {
    guardrails: (): Promise<Guardrails> => unwrap(api.GET('/api/store/guardrails')),
    categories: (): Promise<string[]> => unwrap(api.GET('/api/store/categories')),
    markdown: (id: string): Promise<EntityMarkdown> =>
      unwrap(
        api.GET('/api/store/entities/{entity_id}/markdown', {
          params: { path: { entity_id: id } },
        }),
      ),
    pool: async (): Promise<StoreEntitySummary[]> => {
      const list = (type: string) =>
        unwrap(api.GET('/api/store/entities', { params: { query: { type, limit: 100 } } }))
      const [skills, agents] = await Promise.all([list('skill'), list('agent')])
      return [...skills.items, ...agents.items]
    },
    shareTargets: (): Promise<ShareTarget[]> => unwrap(api.GET('/api/sharing/groups')),
    share: (id: string, groupIds: string[]) =>
      unwrap(
        api.PUT('/api/sharing/{resource_type}/{resource_id}', {
          params: { path: { resource_type: 'store_entity', resource_id: id } },
          body: { group_ids: groupIds, confirm_broad_share: false },
        }),
      ),
    checkMarkdown: (body: MarkdownPayload) => dryRunMarkdown(body, false),
    precheckMarkdown: (body: MarkdownPayload) => dryRunMarkdown(body, true),
    createMarkdown: async (body: MarkdownPayload): Promise<Created> => {
      const raw: unknown = await unwrap(
        api.POST('/api/store/entities/from-markdown', {
          body: { access: 'everyone', ...body, dry_run: false, include_llm: false },
        }),
      )
      return createdSchema.parse(raw)
    },
    updateMarkdown: async (id: string, body: UpdateFromMarkdown): Promise<Created> => {
      const raw: unknown = await unwrap(
        api.PUT('/api/store/entities/{entity_id}/from-markdown', {
          params: { path: { entity_id: id } },
          body,
        }),
      )
      return createdSchema.parse(raw)
    },
    checkComponents: async (body: ComponentsPayload): Promise<BundlePreview> => {
      const raw: unknown = await unwrap(
        api.POST('/api/store/entities/from-components', {
          body: { access: 'everyone', ...body, dry_run: true },
        }),
      )
      return previewSchema.parse(raw)
    },
    createComponents: async (body: ComponentsPayload): Promise<Created> => {
      const raw: unknown = await unwrap(
        api.POST('/api/store/entities/from-components', {
          body: { access: 'everyone', ...body, dry_run: false },
        }),
      )
      return createdSchema.parse(raw)
    },
    checkBundle: async (fields: Record<string, string | File>): Promise<BundlePreview> => {
      const raw: unknown = await unwrap(
        api.POST('/api/store/entities/preview', {
          body: { file: '', type: 'plugin' },
          bodySerializer: () => formBody(fields),
        }),
      )
      return previewSchema.parse(raw)
    },
    createBundle: async (fields: Record<string, string | File>): Promise<Created> => {
      const raw: unknown = await unwrap(
        api.POST('/api/store/entities', {
          body: { file: '', type: 'plugin', access: '', publisher_kind: '', docs: [] },
          bodySerializer: () => formBody(fields),
        }),
      )
      return createdSchema.parse(raw)
    },
    turn: async (body: TurnBody, signal: AbortSignal): Promise<TurnReply> => {
      const raw: unknown = await unwrap(
        api.POST('/api/store/entities/builder/turn', { body, signal }),
      )
      return turnSchema.parse(raw)
    },
    previewAgent: async (name: string, body: string): Promise<string> => {
      const raw: unknown = await unwrap(
        api.POST('/api/store/entities/builder/preview-agent', { body: { name, body } }),
      )
      return previewAgentSchema.parse(raw).slug
    },
    openPreview: async (
      preview: { agentSlug: string } | { skill: { name: string; body: string } },
    ) => {
      const session = await unwrap(
        api.POST('/api/chat/sessions', {
          body: {
            surface: 'web',
            memory_off: false,
            ...('agentSlug' in preview
              ? { agent_slug: preview.agentSlug }
              : { preview_skill: preview.skill }),
          },
        }),
      )
      return previewSessionSchema.parse(session).id
    },
    archivePreview: (id: string) =>
      unwrap(
        api.DELETE('/api/chat/sessions/{chat_id}', {
          params: { path: { chat_id: id } },
          keepalive: true,
        }),
      ),
    status: async (id: string): Promise<EntityStatus> => {
      const raw: unknown = await unwrap(
        api.GET('/api/store/entities/{entity_id}/status', {
          params: { path: { entity_id: id } },
        }),
      )
      return statusSchema.parse(raw)
    },
  }
}

export type SkillBuilderApi = ReturnType<typeof skillBuilderApi>
