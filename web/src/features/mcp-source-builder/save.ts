import { errorMessage } from '../mcp-sources/api'
import type { Group } from '../mcp-sources/types'
import type { McpSourceBuilderApi } from './api'
import {
  connectionPayload,
  signsInPerUser,
  sourceScope,
  type BuilderTool,
  type McpDraft,
} from './draft'

export interface SaveInput {
  draft: McpDraft
  secret: string
  tools: BuilderTool[]
  groupIds: string[]
  savedId: string | null
}

export class SaveError extends Error {
  constructor(
    message: string,
    readonly savedId: string | null,
  ) {
    super(message)
  }
}

export function sourcePath(id: string): string {
  return `/admin/mcp-sources/${encodeURIComponent(id)}`
}

export function authorizePath(id: string): string {
  return `/api/mcp/sources/${encodeURIComponent(id)}/oauth/authorize?origin=admin`
}

export function registerLabel(
  draft: McpDraft,
  tools: BuilderTool[],
  groupIds: string[],
  groups: Group[],
): string {
  if (signsInPerUser(draft)) return 'Register and sign in'
  const enabled = tools.filter((tool) => tool.enabled)
  if (groupIds.length === 0 || enabled.length === 0) return 'Register source'
  const who =
    groupIds.length === 1
      ? (groups.find((group) => group.id === groupIds[0])?.name ?? '1 group')
      : `${groupIds.length} groups`
  const writes = enabled.filter((tool) => tool.readOnly === false).length
  const unmarked = enabled.filter((tool) => tool.readOnly == null).length
  const parts = [writes && `${writes} can write`, unmarked && `${unmarked} unmarked`].filter(
    Boolean,
  )
  const detail = parts.length ? ` (${parts.join(', ')})` : ''
  return `Register and give ${who} ${enabled.length} ${enabled.length === 1 ? 'tool' : 'tools'}${detail}`
}

async function step(prefix: string, savedId: string, run: () => Promise<unknown>): Promise<void> {
  try {
    await run()
  } catch (error) {
    throw new SaveError(`${prefix}${errorMessage(error, 'unknown error')}`, savedId)
  }
}

export async function saveSource(client: McpSourceBuilderApi, input: SaveInput): Promise<string> {
  const { draft, secret, tools, groupIds } = input
  const oauth = signsInPerUser(draft)
  let id = input.savedId
  if (!id) {
    try {
      id = await client.create({
        name: draft.name.trim(),
        enabled: true,
        scope: sourceScope(draft),
        ...connectionPayload(draft),
        ...(oauth && groupIds.length ? { member_access_group_ids: groupIds } : {}),
      })
    } catch (error) {
      throw new SaveError(errorMessage(error, 'Could not register the source.'), null)
    }
  }
  const savedId = id
  if (secret.trim() && draft.auth_method === 'bearer') {
    await step('Registered, but storing the secret failed: ', savedId, () =>
      client.setSecret(savedId, secret.trim()),
    )
  }
  const enabled = tools.filter((tool) => tool.enabled)
  await step('Registered, but adding the tools failed: ', savedId, async () => {
    for (const tool of enabled) await client.registerTool(savedId, tool)
  })
  await step('Registered, but granting access failed: ', savedId, async () => {
    if (oauth) {
      if (input.savedId && groupIds.length) await client.setMemberAccess(savedId, groupIds)
      return
    }
    if (enabled.length === 0) return
    for (const groupId of groupIds) await client.grantGroup(savedId, groupId)
  })
  if (oauth && !draft.introspected) {
    await step('Registered, but setting up the sign-in failed: ', savedId, () =>
      client.registerOAuthClient(savedId),
    )
    return authorizePath(savedId)
  }
  return sourcePath(savedId)
}

export function saveFailure(error: unknown): { text: string; savedId: string | null } {
  if (error instanceof SaveError) {
    const resume = error.savedId
      ? ' The source is registered — press Save again to finish the rest.'
      : ''
    return { text: `${error.message}${resume}`, savedId: error.savedId }
  }
  return { text: errorMessage(error, 'Could not register the source.'), savedId: null }
}
