import { ApiError } from '../../api/errors'
import {
  connectionReason,
  errorMessage,
  isPublicUrlMissing,
  oauthDiscoveryDetail,
  type McpSourcesApi,
} from './api'
import { alternativeName, catalogSourceName, endpointParams, resolveEndpoint } from './catalog'
import { mcpDisplayNamesOn } from './displayName'
import * as copy from './connectCopy'
import { isAbandonable, type ConnectAction, type ConnectState } from './connectReducer'
import type { CatalogEntry, Group, OAuthClientConfigRequest } from './types'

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
  endpoint: string,
): Promise<string | null> {
  const name = state.nameOverride ?? catalogSourceName(entry)
  const oauth = entry.auth_type === 'oauth'
  const admins = oauth
    ? (await fx.client.groups()).find((group) => group.is_system && group.name === 'Admin')
    : undefined
  try {
    return await fx.client.create({
      ...(admins ? { member_access_group_ids: [admins.id] } : {}),
      name,
      ...(mcpDisplayNamesOn() && entry.name.trim() ? { display_name: entry.name.trim() } : {}),
      transport: entry.transport,
      url: endpoint,
      enabled: true,
      scope: oauth ? 'per_user' : 'shared',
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

export async function submit(
  fx: ConnectEffects,
  state: ConnectState,
  token: string,
  params: Record<string, string>,
) {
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
      const created = await createSource(fx, state, entry, resolveEndpoint(entry, params))
      if (stale()) {
        if (created) await fx.client.remove(created).catch(() => undefined)
        return
      }
      if (created === null) return
      fx.dispatch({ type: 'hold', sourceId: created })
      id = created
    } else if (endpointParams(entry).length > 0) {
      await fx.client.update(id, { url: resolveEndpoint(entry, params) })
      if (stale()) return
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
      fx.dispatch({ type: 'enable', entry, signInRedirectUri })
      await fx.onChanged()
      return
    }

    try {
      await fx.client.introspect(id)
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
    fx.dispatch({ type: 'enable', entry, signInRedirectUri: null })
    await fx.onChanged()
  } catch (e) {
    if (!stale()) fx.dispatch({ type: 'fail', message: errorMessage(e, copy.GENERIC_FAILURE) })
  } finally {
    if (!stale()) fx.dispatch({ type: 'idle' })
  }
}

export async function enable(fx: ConnectEffects, state: ConnectState, groups: Group[]) {
  const { phase, sourceId: id } = state
  const groupIds = [...state.selectedGroups]
  if (state.busy || phase.kind !== 'enable' || id === null) return
  if (groupIds.length === 0) {
    fx.dispatch({ type: 'fail', message: copy.PICK_A_GROUP })
    return
  }
  const { entry, signInRedirectUri } = phase
  const oauth = entry.auth_type === 'oauth'
  const stale = fx.beginRun()
  fx.dispatch({ type: 'start', cancelLeaving: false })
  try {
    const outcome = await fx.client.enable(id, groupIds, state.allowWrites)
    if (stale()) return
    const names = groupIds.map((groupId) => {
      const group = groups.find((candidate) => candidate.id === groupId)
      return group ? group.display_name || group.name : groupId
    })
    fx.dispatch({
      type: 'result',
      entry,
      sourceId: id,
      title: copy.enabledTitle(entry.name),
      lines: copy.enabledLines(names, oauth, state.allowWrites, outcome.discovery),
      signInRedirectUri,
      oauth,
    })
    await fx.onChanged()
  } catch (e) {
    if (!stale()) fx.dispatch({ type: 'fail', message: errorMessage(e, copy.ENABLE_FAILED) })
  } finally {
    if (!stale()) fx.dispatch({ type: 'idle' })
  }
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
    fx.dispatch({ type: 'enable', entry, signInRedirectUri: null })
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
