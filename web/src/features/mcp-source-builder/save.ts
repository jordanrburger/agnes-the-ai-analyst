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
import { pluralWord } from '../../patterns/pluralize'
import { mcpDisplayNamesOn } from '../mcp-sources/displayName'

function namePayload(draft: McpDraft): { name: string } | { display_name: string } {
  const name = draft.name.trim()
  return mcpDisplayNamesOn() ? { display_name: name } : { name }
}

export interface SaveInput {
  draft: McpDraft
  secret: string
  tools: BuilderTool[]
  groupIds: string[]
  groups: Group[]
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
  const shared = enabled.length - writes - unmarked
  const parts = [writes && `${writes} that write`, unmarked && `${unmarked} unmarked`].filter(
    Boolean,
  )
  const detail = parts.length ? `; ${parts.join(' and ')} stay admin-only` : ''
  return `Register and give ${who} ${shared} read-only ${pluralWord(shared, 'tool')}${detail}`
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
  const memberGroups = oauth ? memberAccessGroups(groupIds, input.groups) : []
  let id = input.savedId
  if (!id) {
    try {
      id = await client.create({
        ...namePayload(draft),
        enabled: true,
        scope: sourceScope(draft),
        ...connectionPayload(draft),
        ...(memberGroups.length ? { member_access_group_ids: memberGroups } : {}),
      })
    } catch (error) {
      throw new SaveError(errorMessage(error, 'Could not register the source.'), null)
    }
  }
  const savedId = id
  if (input.savedId) {
    await step('Registered, but updating the connection failed: ', savedId, () =>
      client.update(savedId, updatePayload(draft)),
    )
  }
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
      if (!input.savedId) return
      const members = memberAccessGroups(groupIds, input.groups)
      if (members.length) await client.setMemberAccess(savedId, members)
      else await client.clearMemberAccess(savedId)
      return
    }
    if (enabled.length === 0) return
    for (const groupId of groupIds) await client.grantGroup(savedId, groupId)
  })
  if (!oauth) return sourcePath(savedId)
  try {
    await client.registerOAuthClient(savedId)
  } catch {
    return sourcePath(savedId)
  }
  return authorizePath(savedId)
}

function memberAccessGroups(groupIds: string[], groups: Group[]): string[] {
  if (groupIds.length) return groupIds
  const everyone = groups.find((group) => group.is_system && group.name === 'Everyone')
  return everyone ? [everyone.id] : []
}

export function updatePayload(draft: McpDraft, withName: boolean = true) {
  const stdio = draft.transport === 'stdio'
  const connection = connectionPayload(draft)
  return {
    ...(withName ? namePayload(draft) : {}),
    scope: sourceScope(draft),
    transport: draft.transport,
    url: stdio ? null : (connection.url ?? null),
    command: stdio ? (connection.command ?? null) : null,
    args: stdio ? (connection.args ?? []) : null,
    auth_method: connection.auth_method ?? null,
    auth_secret_env: connection.auth_secret_env ?? null,
  }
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
