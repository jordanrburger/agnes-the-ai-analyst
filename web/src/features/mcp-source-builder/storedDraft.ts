import { z } from 'zod'
import type { BuilderMessage } from '../../patterns'
import { EMPTY_DRAFT, type BuilderTool, type McpDraft } from './draft'

const DRAFT_KEY = 'agnes_mcp_builder_draft_v1'

const Message = z.object({ role: z.enum(['user', 'assistant']), text: z.string() })

const Tool = z.object({
  name: z.string(),
  description: z.string().nullable(),
  inputSchema: z.record(z.string(), z.unknown()).nullable(),
  readOnly: z.boolean().nullable(),
  enabled: z.boolean(),
})

const Stored = z.object({
  draft: z
    .object({
      name: z.string(),
      transport: z.string(),
      url: z.string(),
      command: z.string(),
      args: z.array(z.string()),
      auth_method: z.string(),
      auth_secret_env: z.string(),
      scope: z.string(),
      auth_decided: z.boolean(),
      introspected: z.boolean(),
      tool_names: z.array(z.string()),
    })
    .partial(),
  tools: z.array(Tool).catch([]),
  groupIds: z.array(z.string()).catch([]),
  messages: z.array(Message).catch([]),
  savedId: z.string().nullable().catch(null),
})

export interface StoredMcpDraft {
  draft: McpDraft
  tools: BuilderTool[]
  groupIds: string[]
  messages: BuilderMessage[]
  savedId: string | null
}

export function readMcpDraft(
  storage: Storage | null = localStorageOrNull(),
): StoredMcpDraft | null {
  try {
    const raw = storage?.getItem(DRAFT_KEY)
    if (!raw) return null
    const parsed = Stored.safeParse(JSON.parse(raw))
    if (!parsed.success) return null
    const draft = { ...EMPTY_DRAFT, ...parsed.data.draft }
    return {
      ...parsed.data,
      draft: { ...draft, introspected: draft.introspected && !needsToken(draft) },
    }
  } catch {
    return null
  }
}

export function writeMcpDraft(
  stored: StoredMcpDraft,
  storage: Storage | null = localStorageOrNull(),
): void {
  try {
    storage?.setItem(DRAFT_KEY, JSON.stringify(stored))
  } catch {
    return
  }
}

export function discardMcpDraft(storage: Storage | null = localStorageOrNull()): void {
  try {
    storage?.removeItem(DRAFT_KEY)
  } catch {
    return
  }
}

function needsToken(draft: McpDraft): boolean {
  return draft.auth_method === 'bearer' && !draft.auth_secret_env.trim()
}

function localStorageOrNull(): Storage | null {
  try {
    return window.localStorage
  } catch {
    return null
  }
}
