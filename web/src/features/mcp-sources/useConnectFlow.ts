import { useCallback, useRef, useState } from 'react'
import { ApiError } from '../../api/errors'
import { oauthDiscoveryDetail, type McpSourcesApi } from './api'
import { alternativeName, catalogSourceName } from './catalog'
import type {
  CatalogEntry,
  DiscoveredTool,
  OAuthClientConfigRequest,
  OAuthDiscoveryDetail,
} from './types'

export type ConnectPhase =
  | { kind: 'browse' }
  | { kind: 'form'; entry: CatalogEntry; failure: string | null }
  | { kind: 'curation'; entry: CatalogEntry; tools: DiscoveredTool[] }
  | { kind: 'grant'; entry: CatalogEntry; registered: number }
  | { kind: 'oauth-done'; entry: CatalogEntry }
  | { kind: 'oauth-manual'; entry: CatalogEntry; detail: OAuthDiscoveryDetail }

export interface ErrorLink {
  label: string
  href: string
}

const SERVER_CONFIG_LINK: ErrorLink = {
  label: 'Open Server config',
  href: '/admin/server-config',
}

export type Notify = (message: string, kind: 'success' | 'error') => void

export interface ConnectFlowDeps {
  client: McpSourcesApi
  notify: Notify
  onChanged: () => Promise<unknown> | void
  onClose: () => void
}

const messageOf = (error: unknown, fallback: string) =>
  error instanceof Error && error.message ? error.message : fallback

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`

export function useConnectFlow({ client, notify, onChanged, onClose }: ConnectFlowDeps) {
  const [phase, setPhase] = useState<ConnectPhase>({ kind: 'browse' })
  const [error, setError] = useState<string | null>(null)
  const [errorLink, setErrorLink] = useState<ErrorLink | null>(null)
  const [busy, setBusy] = useState(false)
  const [selectedTools, setSelectedTools] = useState<ReadonlySet<string>>(new Set())
  const [selectedGroups, setSelectedGroups] = useState<ReadonlySet<string>>(new Set())
  const [hasSource, setHasSource] = useState(false)
  const sourceId = useRef<string | null>(null)
  const nameOverride = useRef<string | null>(null)

  const abandonable =
    hasSource &&
    (phase.kind === 'oauth-manual' || (phase.kind === 'form' && phase.failure !== null))

  const showError = useCallback((message: string, link: ErrorLink | null = null) => {
    setError(message)
    setErrorLink(link)
  }, [])

  const clearError = useCallback(() => {
    setError(null)
    setErrorLink(null)
  }, [])

  const holdSource = useCallback((id: string | null) => {
    sourceId.current = id
    setHasSource(id !== null)
  }, [])

  const reset = useCallback(() => {
    holdSource(null)
    nameOverride.current = null
    clearError()
    setBusy(false)
    setSelectedTools(new Set())
    setSelectedGroups(new Set())
    setPhase({ kind: 'browse' })
  }, [holdSource])

  const choose = useCallback(
    (entry: CatalogEntry) => {
      holdSource(null)
      nameOverride.current = null
      clearError()
      setPhase({ kind: 'form', entry, failure: null })
    },
    [holdSource],
  )

  const backToCatalog = useCallback(() => {
    clearError()
    setPhase({ kind: 'browse' })
  }, [])

  const finish = useCallback(
    async (message: string, kind: 'success' | 'error' = 'success') => {
      notify(message, kind)
      reset()
      onClose()
      await onChanged()
    },
    [notify, onChanged, onClose, reset],
  )

  const abandon = useCallback(async () => {
    const id = sourceId.current
    const name = phase.kind === 'browse' ? 'the source' : phase.entry.name
    reset()
    onClose()
    if (!id) return
    try {
      await client.remove(id)
      notify(`${name} wasn't kept.`, 'success')
    } catch (e) {
      notify(
        `Couldn't remove the incomplete ${name} registration: ${messageOf(e, 'unknown error')}. It's still in the list.`,
        'error',
      )
    }
    await onChanged()
  }, [client, notify, onChanged, onClose, phase, reset])

  const dismiss = useCallback(async () => {
    if (abandonable) {
      await abandon()
      return
    }
    const changed = hasSource
    reset()
    onClose()
    if (changed) await onChanged()
  }, [abandon, abandonable, hasSource, onChanged, onClose, reset])

  const createSource = useCallback(
    async (entry: CatalogEntry): Promise<'created' | 'name-taken'> => {
      const name = nameOverride.current ?? catalogSourceName(entry)
      try {
        holdSource(
          await client.create({
            name,
            transport: entry.transport,
            url: entry.endpoint,
            enabled: true,
            scope: entry.auth_type === 'oauth' ? 'per_user' : 'shared',
            auth_method: entry.auth_type === 'none' ? null : entry.auth_type,
          }),
        )
        return 'created'
      } catch (e) {
        if (e instanceof ApiError && e.status === 409) {
          nameOverride.current = alternativeName(name)
          showError(
            `A source named "${name}" already exists. Retrying as "${nameOverride.current}", press Connect again, or open the existing one to check whether it's the same connection.`,
          )
          return 'name-taken'
        }
        throw e
      }
    },
    [client, holdSource],
  )

  const submit = useCallback(
    async (token: string) => {
      if (busy || phase.kind !== 'form') return
      const { entry } = phase
      const secret = token.trim()
      if (entry.auth_type === 'bearer' && !secret) {
        showError('Enter a token to continue.')
        return
      }
      clearError()
      setBusy(true)
      try {
        if (sourceId.current === null && (await createSource(entry)) === 'name-taken') return
        const id = sourceId.current as string

        if (entry.auth_type === 'bearer') await client.setSecret(id, secret)

        if (entry.auth_type === 'oauth') {
          try {
            await client.registerOAuthClient(id)
          } catch (e) {
            const manual = oauthDiscoveryDetail(e)
            if (manual) {
              setPhase({ kind: 'oauth-manual', entry, detail: manual })
              return
            }
            const reason = messageOf(e, 'unknown error').replace(/[.\s]+$/, '')
            const failure = `${entry.name}'s OAuth client could not be created: ${reason}. Press Connect to retry, or Remove and close to delete the incomplete registration.`
            setPhase({ kind: 'form', entry, failure })
            showError(failure, reason.includes('server.public_url') ? SERVER_CONFIG_LINK : null)
            return
          }
          setPhase({ kind: 'oauth-done', entry })
          await onChanged()
          return
        }

        let tools: DiscoveredTool[]
        try {
          tools = await client.introspect(id)
        } catch (e) {
          await finish(
            `Registered ${entry.name}, but the connection test failed: ${messageOf(e, 'unknown error')}. Open it from the list to fix it.`,
            'error',
          )
          return
        }
        if (tools.length === 0) {
          await finish(`Connected to ${entry.name}, but it didn't report any tools.`)
          return
        }
        setSelectedTools(new Set(tools.filter((t) => t.readOnly).map((t) => t.name)))
        setPhase({ kind: 'curation', entry, tools })
      } catch (e) {
        showError(messageOf(e, 'Something went wrong.'))
      } finally {
        setBusy(false)
      }
    },
    [busy, client, createSource, finish, onChanged, phase],
  )

  const registerTools = useCallback(async () => {
    const id = sourceId.current
    if (busy || phase.kind !== 'curation' || id === null) return
    const { entry } = phase
    const selected = phase.tools.filter((t) => selectedTools.has(t.name))
    clearError()
    setBusy(true)
    try {
      if (selected.length === 0) {
        await finish(
          `Connected to ${entry.name}, no tools turned on yet. Turn some on from its page whenever you're ready.`,
        )
        return
      }
      for (const tool of selected) {
        try {
          await client.registerTool(id, tool)
        } catch (e) {
          if (!(e instanceof ApiError && e.status === 409)) throw e
        }
      }
      setPhase({ kind: 'grant', entry, registered: selected.length })
    } catch (e) {
      showError(messageOf(e, 'Could not register the selected tools.'))
    } finally {
      setBusy(false)
    }
  }, [busy, client, finish, phase, selectedTools])

  const grant = useCallback(async () => {
    const id = sourceId.current
    const groupIds = [...selectedGroups]
    if (busy || phase.kind !== 'grant' || id === null) return
    if (groupIds.length === 0) {
      showError('Pick at least one group, or skip for now.')
      return
    }
    const { entry } = phase
    clearError()
    setBusy(true)
    try {
      let adminOnly = 0
      for (const groupId of groupIds) {
        const outcome = await client.grant(id, groupId)
        adminOnly = Math.max(adminOnly, outcome.adminOnly)
      }
      const groups = plural(groupIds.length, 'group')
      const writes =
        adminOnly > 0
          ? ` ${plural(adminOnly, 'write tool')} stay${adminOnly === 1 ? 's' : ''} admin-only until you allow ${adminOnly === 1 ? 'it' : 'them'} per tool.`
          : ''
      await finish(`${entry.name} connected and shared with ${groups}.${writes}`)
    } catch (e) {
      showError(messageOf(e, 'Could not grant access.'))
    } finally {
      setBusy(false)
    }
  }, [busy, client, finish, phase, selectedGroups])

  const skipGrant = useCallback(async () => {
    if (phase.kind !== 'grant') return
    await finish(
      `${phase.entry.name} connected. Give a group access from its page when you're ready.`,
    )
  }, [finish, phase])

  const saveManualClient = useCallback(
    async (body: OAuthClientConfigRequest) => {
      const id = sourceId.current
      if (busy || phase.kind !== 'oauth-manual' || id === null) return
      if (
        !body.client_id.trim() ||
        !body.authorization_endpoint.trim() ||
        !body.token_endpoint.trim()
      ) {
        showError('Client ID, authorization endpoint and token endpoint are required.')
        return
      }
      const { entry } = phase
      clearError()
      setBusy(true)
      try {
        await client.setOAuthClient(id, body)
        setPhase({ kind: 'oauth-done', entry })
        await onChanged()
      } catch (e) {
        showError(messageOf(e, 'Could not save the OAuth client.'))
      } finally {
        setBusy(false)
      }
    },
    [busy, client, onChanged, phase],
  )

  const connectOwnAccount = useCallback(() => {
    const id = sourceId.current
    if (id === null) return
    window.location.assign(
      `/api/mcp/sources/${encodeURIComponent(id)}/oauth/authorize?origin=admin`,
    )
  }, [])

  const doneForNow = useCallback(async () => {
    if (phase.kind !== 'oauth-done') return
    await finish(`${phase.entry.name} registered. Each person connects their own account.`)
  }, [finish, phase])

  return {
    phase,
    error,
    errorLink,
    busy,
    hasSource,
    selectedTools,
    setSelectedTools,
    selectedGroups,
    setSelectedGroups,
    choose,
    backToCatalog,
    submit,
    registerTools,
    grant,
    skipGrant,
    saveManualClient,
    connectOwnAccount,
    doneForNow,
    dismiss,
  }
}
