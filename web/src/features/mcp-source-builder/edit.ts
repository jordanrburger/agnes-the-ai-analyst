import type { components } from '../../api/schema'
import { errorMessage } from '../mcp-sources/api'
import type { McpSourceBuilderApi } from './api'
import {
  EMPTY_DRAFT,
  connectionKey,
  saveBlocker,
  signsInPerUser,
  type BuilderTool,
  type McpDraft,
} from './draft'
import { authorizePath, sourcePath, updatePayload } from './save'
import { mcpDisplayNamesOn, sourceLabel } from '../mcp-sources/displayName'

type SourceDetail = components['schemas']['MCPSourceDetail']
type MemberAccess = components['schemas']['MemberAccess']

export interface EditBaseline {
  id: string
  name: string
  url: string
  draft: McpDraft
  tools: BuilderTool[]
  toolIds: Map<string, { toolId: string; enabled: boolean }>
  groupIds: string[]
  partialGroupIds: string[]
  memberAccess: { enabled: boolean; groupIds: string[]; allowWrites: boolean }
  hasOAuthClient: boolean
}

const NO_ACCESS: EditBaseline['memberAccess'] = { enabled: false, groupIds: [], allowWrites: false }

const toolName = (tool: NonNullable<SourceDetail['tools']>[number]) =>
  tool.original_name || tool.exposed_name || ''

export async function loadBaseline(client: McpSourceBuilderApi, id: string): Promise<EditBaseline> {
  const source: SourceDetail = await client.source(id)
  let memberAccess: EditBaseline['memberAccess'] = NO_ACCESS
  if (source.auth_method === 'oauth') {
    const access: MemberAccess = await client.memberAccess(id)
    memberAccess = {
      enabled: access.enabled,
      groupIds: access.group_ids,
      allowWrites: access.allow_writes,
    }
  }
  const tools: BuilderTool[] = (source.tools ?? []).map((tool) => ({
    name: toolName(tool),
    description: tool.description ?? null,
    inputSchema: (tool.input_schema as Record<string, unknown> | null | undefined) ?? null,
    readOnly: tool.mutating === false,
    enabled: tool.enabled !== false,
  }))
  const groupIds = [...(source.grants ?? [])]
  for (const groupId of memberAccess.groupIds)
    if (!groupIds.includes(groupId)) groupIds.push(groupId)
  return {
    id: source.id,
    name: sourceLabel({ ...source, id }),
    url: source.url ?? '',
    draft: {
      ...EMPTY_DRAFT,
      name: mcpDisplayNamesOn() ? sourceLabel({ ...source, id }) : (source.name ?? ''),
      transport: source.transport || 'http',
      url: source.url ?? '',
      command: source.command ?? '',
      args: source.args ?? [],
      scope: source.scope || 'shared',
      auth_method: source.auth_method ?? '',
      auth_secret_env: source.auth_secret_env ?? '',
      auth_decided: true,
      introspected: tools.length > 0,
      tool_names: tools.map((tool) => tool.name),
    },
    tools,
    toolIds: new Map(
      (source.tools ?? []).map((tool) => [
        toolName(tool),
        { toolId: tool.tool_id, enabled: tool.enabled !== false },
      ]),
    ),
    groupIds,
    partialGroupIds: [...(source.partial_grants ?? [])],
    memberAccess,
    hasOAuthClient: !!source.oauth_client,
  }
}

export function editBlocker(baseline: EditBaseline, draft: McpDraft): string | null {
  const unchanged = connectionKey(draft) === connectionKey(baseline.draft)
  return saveBlocker(unchanged ? { ...draft, introspected: true } : draft)
}

export interface EditInput {
  draft: McpDraft
  secret: string
  tools: BuilderTool[]
  groupIds: string[]
}

export function isEdited(baseline: EditBaseline, input: EditInput): boolean {
  return (
    JSON.stringify(input.draft) !== JSON.stringify(baseline.draft) ||
    !!input.secret.trim() ||
    JSON.stringify(input.tools) !== JSON.stringify(baseline.tools) ||
    [...input.groupIds].sort().join('\n') !== [...baseline.groupIds].sort().join('\n')
  )
}

export function memberAccessUnsaved(baseline: EditBaseline, input: EditInput): boolean {
  return signsInPerUser(input.draft) && !baseline.memberAccess.enabled && input.groupIds.length > 0
}

async function step(prefix: string, run: () => Promise<unknown>): Promise<void> {
  try {
    await run()
  } catch (error) {
    throw new Error(`${prefix}${errorMessage(error, 'unknown error')}`, { cause: error })
  }
}

export async function saveEdit(
  client: McpSourceBuilderApi,
  baseline: EditBaseline,
  input: EditInput,
): Promise<string> {
  const { draft, secret, tools, groupIds } = input
  const id = baseline.id
  const oauth = signsInPerUser(draft)
  const wanted = new Set(tools.filter((tool) => tool.enabled).map((tool) => tool.name))
  const shown = new Set(tools.map((tool) => tool.name))

  if (JSON.stringify(updatePayload(draft)) !== JSON.stringify(updatePayload(baseline.draft))) {
    const withName = !mcpDisplayNamesOn() || draft.name.trim() !== baseline.draft.name.trim()
    await step('Could not save the connection: ', () =>
      client.update(id, updatePayload(draft, withName)),
    )
  }
  if (secret.trim()) {
    await step('Saved, but storing the secret failed: ', () => client.setSecret(id, secret.trim()))
  }
  await step('Saved, but updating the tools failed: ', async () => {
    for (const tool of tools) {
      if (tool.enabled && !baseline.toolIds.has(tool.name)) await client.registerTool(id, tool)
    }
    for (const [name, stored] of baseline.toolIds) {
      if (stored.enabled && shown.has(name) && !wanted.has(name)) {
        await client.setToolEnabled(stored.toolId, false)
      } else if (!stored.enabled && wanted.has(name)) {
        await client.setToolEnabled(stored.toolId, true)
      }
    }
  })
  await step('Saved, but updating access failed: ', async () => {
    const held = baseline.memberAccess
    if (oauth && groupIds.length) {
      const same = [...held.groupIds].sort().join('\n') === [...groupIds].sort().join('\n')
      if (!(held.enabled && same)) await client.setMemberAccess(id, groupIds, held.allowWrites)
    } else {
      for (const groupId of groupIds) {
        if (!baseline.groupIds.includes(groupId)) await client.grantGroup(id, groupId)
      }
    }
    for (const groupId of baseline.groupIds) {
      if (!groupIds.includes(groupId)) await client.revokeGroup(id, groupId)
    }
    if (!groupIds.length && held.enabled) await client.clearMemberAccess(id)
  })
  if (!oauth || draft.introspected) return sourcePath(id)
  if (baseline.hasOAuthClient && baseline.url === draft.url.trim()) return authorizePath(id)
  try {
    await client.registerOAuthClient(id)
  } catch {
    return sourcePath(id)
  }
  return authorizePath(id)
}
