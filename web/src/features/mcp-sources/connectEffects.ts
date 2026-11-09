import { ApiError } from '../../api/errors'
import {
  connectionReason,
  errorMessage,
  isPublicUrlMissing,
  oauthDiscoveryDetail,
  type McpSourcesApi,
} from './api'
import { alternativeName, catalogSourceName } from './catalog'
import { mcpDisplayNamesOn } from './displayName'
import * as copy from './connectCopy'
import {
  isAbandonable,
  type ConnectAction,
  type ConnectState,
  type Reached,
} from './connectReducer'
import type { CatalogEntry, DiscoveredTool, OAuthClientConfigRequest } from './types'

export type Notify = (message: string, kind: copy.NoticeKind) => void

export interface ConnectEffects {
  client: McpSourcesApi
  brand: string
  notify: Notify
  onChanged: () => Promise<unknown> | void
  onClose: () => void
  dispatch: (action: ConnectAction) => void
  reset: () => void
  beginRun: () => () => boolean
}

export function staleGuard(epoch: { current: number }) {
  const run = epoch.current
  return () => run !== epoch.current
}

const NOTHING_REACHED: Reached = { toolsRegistered: false, accessGranted: false }

async function showResult(
  fx: ConnectEffects,
  entry: CatalogEntry,
  sourceId: string,
  title: string,
  lines: string[],
  reached: Reached,
) {
  fx.dispatch({ type: 'result', entry, sourceId, title, lines, ...reached })
  await fx.onChanged()
}

async function finish(fx: ConnectEffects, message: string) {
  fx.notify(message, 'success')
  fx.reset()
  fx.onClose()
  await fx.onChanged()
}

export async function leave(
  fx: ConnectEffects,
  state: ConnectState,
  closePanel: boolean,
  discard: boolean,
) {
  const { sourceId: id, phase: from } = state
  fx.reset()
  if (closePanel) fx.onClose()
  if (id === null) return
  if (discard) {
    const name = from.kind === 'browse' ? 'the source' : from.entry.name
    try {
      await fx.client.remove(id)
      fx.notify(copy.setupCancelled(name), 'success')
    } catch (e) {
      fx.notify(copy.removeFailed(name, errorMessage(e, copy.UNKNOWN_ERROR)), 'error')
    }
  } else {
    const notice = copy.unfinishedNotice(from)
    if (notice) fx.notify(notice.text, notice.kind)
  }
  await fx.onChanged()
}

export async function dismiss(fx: ConnectEffects, state: ConnectState) {
  if (state.busy) return
  if (isAbandonable(state) && !state.leaving) {
    fx.dispatch({ type: 'leaving', leaving: true })
    return
  }
  await leave(fx, state, true, isAbandonable(state))
}

export async function discard(fx: ConnectEffects, state: ConnectState) {
  if (state.busy) return
  await leave(fx, state, true, isAbandonable(state))
}

export async function settle(fx: ConnectEffects, state: ConnectState) {
  if (state.phase.kind === 'browse' && state.sourceId === null) return
  await leave(fx, state, false, false)
}

async function createSource(
  fx: ConnectEffects,
  state: ConnectState,
  entry: CatalogEntry,
): Promise<string | null> {
  const name = state.nameOverride ?? catalogSourceName(entry)
  try {
    return await fx.client.create({
      name,
      ...(mcpDisplayNamesOn() && entry.name.trim() ? { display_name: entry.name.trim() } : {}),
      transport: entry.transport,
      url: entry.endpoint,
      enabled: true,
      scope: entry.auth_type === 'oauth' ? 'per_user' : 'shared',
      auth_method: entry.auth_type === 'none' ? null : entry.auth_type,
    })
  } catch (e) {
    if (e instanceof ApiError && e.status === 409) {
      const alternative = alternativeName(name)
      fx.dispatch({
        type: 'name-taken',
        alternative,
        message: copy.nameTaken(name, alternative),
      })
      return null
    }
    throw e
  }
}

export async function submit(fx: ConnectEffects, state: ConnectState, token: string) {
  const { phase } = state
  if (state.busy || phase.kind !== 'form') return
  const { entry } = phase
  const secret = token.trim()
  if (entry.auth_type === 'bearer' && !secret) {
    fx.dispatch({ type: 'fail', message: copy.TOKEN_REQUIRED })
    return
  }
  const stale = fx.beginRun()
  fx.dispatch({ type: 'start', cancelLeaving: true })
  try {
    let id = state.sourceId
    if (id === null) {
      const created = await createSource(fx, state, entry)
      if (stale()) {
        if (created) await fx.client.remove(created).catch(() => undefined)
        return
      }
      if (created === null) return
      fx.dispatch({ type: 'hold', sourceId: created })
      id = created
    }

    if (entry.auth_type === 'bearer') {
      await fx.client.setSecret(id, secret)
      if (stale()) return
    }

    if (entry.auth_type === 'oauth') {
      let signInRedirectUri: string | null = null
      try {
        const client = await fx.client.registerOAuthClient(id)
        if (client.google_sign_in_client) signInRedirectUri = client.redirect_uri ?? null
      } catch (e) {
        if (stale()) return
        const detail = oauthDiscoveryDetail(e)
        if (detail) {
          fx.dispatch({ type: 'oauth-manual', entry, detail })
          return
        }
        fx.dispatch({
          type: 'form-failed',
          entry,
          failure: copy.oauthClientFailed(entry.name, errorMessage(e, copy.UNKNOWN_ERROR)),
          link: isPublicUrlMissing(e) ? copy.SERVER_CONFIG_LINK : null,
        })
        return
      }
      if (stale()) return
      fx.dispatch({ type: 'oauth-done', entry, signInRedirectUri })
      await fx.onChanged()
      return
    }

    let tools: DiscoveredTool[]
    try {
      tools = await fx.client.introspect(id)
    } catch (e) {
      if (stale()) return
      fx.dispatch({
        type: 'form-failed',
        entry,
        failure: copy.connectionTestFailed(
          connectionReason(errorMessage(e, copy.UNKNOWN_ERROR)),
          entry.auth_type === 'bearer',
        ),
      })
      return
    }
    if (stale()) return
    if (tools.length === 0) {
      await showResult(
        fx,
        entry,
        id,
        copy.connectedTitle(entry.name),
        copy.NO_TOOLS_REPORTED,
        NOTHING_REACHED,
      )
      return
    }
    fx.dispatch({ type: 'curation', entry, tools })
  } catch (e) {
    if (!stale()) fx.dispatch({ type: 'fail', message: errorMessage(e, copy.GENERIC_FAILURE) })
  } finally {
    if (!stale()) fx.dispatch({ type: 'idle' })
  }
}

export async function registerTools(fx: ConnectEffects, state: ConnectState) {
  const { phase, sourceId: id } = state
  if (state.busy || phase.kind !== 'curation' || id === null) return
  const { entry } = phase
  const selected = phase.tools.filter((t) => state.selectedTools.has(t.name))
  const stale = fx.beginRun()
  fx.dispatch({ type: 'start', cancelLeaving: false })
  const skipped: string[] = []
  let attempted = 0
  try {
    if (selected.length === 0) {
      await showResult(
        fx,
        entry,
        id,
        copy.connectedTitle(entry.name),
        copy.NO_TOOLS_SELECTED,
        NOTHING_REACHED,
      )
      return
    }
    for (const tool of selected) {
      fx.dispatch({ type: 'progress', text: copy.registering(attempted + 1, selected.length) })
      try {
        await fx.client.registerTool(id, tool)
      } catch (e) {
        if (stale()) return
        if (e instanceof ApiError && e.status === 409 && e.detail === 'tool_id_exists') {
          await fx.client.adoptExistingTool(id, tool)
          if (stale()) return
          attempted += 1
          continue
        }
        if (e instanceof ApiError && e.status === 409 && e.detail === 'tool_name_reserved') {
          skipped.push(tool.name)
          attempted += 1
          continue
        }
        throw e
      }
      if (stale()) return
      attempted += 1
    }
    if (skipped.length === selected.length) {
      fx.dispatch({ type: 'fail', message: copy.allToolsReserved(skipped, fx.brand) })
      return
    }
    fx.dispatch({ type: 'grant', entry, registered: selected.length - skipped.length, skipped })
  } catch (e) {
    if (stale()) return
    fx.dispatch({
      type: 'fail',
      message: copy.registrationStopped(
        attempted - skipped.length,
        selected.length,
        errorMessage(e, copy.UNKNOWN_ERROR),
      ),
    })
  } finally {
    if (!stale()) fx.dispatch({ type: 'idle' })
  }
}

export async function grant(fx: ConnectEffects, state: ConnectState) {
  const { phase, sourceId: id } = state
  const groupIds = [...state.selectedGroups]
  if (state.busy || phase.kind !== 'grant' || id === null) return
  if (groupIds.length === 0) {
    fx.dispatch({ type: 'fail', message: copy.PICK_A_GROUP })
    return
  }
  const { entry } = phase
  const stale = fx.beginRun()
  fx.dispatch({ type: 'start', cancelLeaving: false })
  try {
    let adminOnly = 0
    for (const groupId of groupIds) {
      const outcome = await fx.client.grant(id, groupId)
      if (stale()) return
      adminOnly = Math.max(adminOnly, outcome.adminOnly)
    }
    await showResult(
      fx,
      entry,
      id,
      copy.connectedTitle(entry.name),
      copy.grantedLines(phase.registered, groupIds.length, adminOnly, phase.skipped, fx.brand),
      { toolsRegistered: true, accessGranted: true },
    )
  } catch (e) {
    if (!stale()) fx.dispatch({ type: 'fail', message: errorMessage(e, copy.GRANT_FAILED) })
  } finally {
    if (!stale()) fx.dispatch({ type: 'idle' })
  }
}

export async function skipGrant(fx: ConnectEffects, state: ConnectState) {
  const { phase, sourceId: id } = state
  if (state.busy || phase.kind !== 'grant' || id === null) return
  await showResult(
    fx,
    phase.entry,
    id,
    copy.connectedTitle(phase.entry.name),
    copy.grantSkippedLines(phase.registered, phase.entry.name),
    { toolsRegistered: true, accessGranted: false },
  )
}

export async function saveManualClient(
  fx: ConnectEffects,
  state: ConnectState,
  body: OAuthClientConfigRequest,
) {
  const { phase, sourceId: id } = state
  if (state.busy || phase.kind !== 'oauth-manual' || id === null) return
  if (
    !body.client_id.trim() ||
    !body.authorization_endpoint.trim() ||
    !body.token_endpoint.trim()
  ) {
    fx.dispatch({ type: 'fail', message: copy.MANUAL_CLIENT_REQUIRED })
    return
  }
  const { entry } = phase
  const stale = fx.beginRun()
  fx.dispatch({ type: 'start', cancelLeaving: true })
  try {
    await fx.client.setOAuthClient(id, body)
    if (stale()) return
    fx.dispatch({ type: 'oauth-done', entry, signInRedirectUri: null })
    await fx.onChanged()
  } catch (e) {
    if (!stale()) fx.dispatch({ type: 'fail', message: errorMessage(e, copy.MANUAL_CLIENT_FAILED) })
  } finally {
    if (!stale()) fx.dispatch({ type: 'idle' })
  }
}

export function connectOwnAccount(state: ConnectState) {
  if (state.sourceId === null) return
  window.location.assign(
    `/api/mcp/sources/${encodeURIComponent(state.sourceId)}/oauth/authorize?origin=admin`,
  )
}

export async function doneForNow(fx: ConnectEffects, state: ConnectState) {
  if (state.phase.kind !== 'oauth-done') return
  await finish(fx, copy.setUpNotice(state.phase.entry.name))
}
