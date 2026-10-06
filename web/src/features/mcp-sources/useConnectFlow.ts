import { useCallback, useRef, useState } from 'react'
import { ApiError } from '../../api/errors'
import {
  connectionReason,
  errorMessage,
  isPublicUrlMissing,
  oauthDiscoveryDetail,
  type McpSourcesApi,
} from './api'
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
  | { kind: 'grant'; entry: CatalogEntry; registered: number; skipped: string[] }
  | { kind: 'oauth-done'; entry: CatalogEntry }
  | { kind: 'oauth-manual'; entry: CatalogEntry; detail: OAuthDiscoveryDetail }
  | {
      kind: 'result'
      entry: CatalogEntry
      sourceId: string
      title: string
      lines: string[]
      toolsRegistered: boolean
      accessGranted: boolean
    }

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
  brand: string
  notify: Notify
  onChanged: () => Promise<unknown> | void
  onClose: () => void
}

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`

const withoutTrailingDot = (text: string) => text.replace(/[.\s]+$/, '')

function unfinishedNotice(phase: ConnectPhase): string | null {
  if (phase.kind === 'curation') {
    return `${phase.entry.name} was added with no tools turned on. Open it from the list to choose tools.`
  }
  if (phase.kind === 'grant') {
    return `${phase.entry.name} is connected, but no group can use it yet. Open it from the list to give access.`
  }
  if (phase.kind === 'oauth-done') {
    return `${phase.entry.name} is set up. Each person connects their own account.`
  }
  if (phase.kind === 'form' || phase.kind === 'oauth-manual') {
    return `${phase.entry.name} was added but can't connect yet. Open it from the list to finish setting it up, or remove it.`
  }
  return null
}

export function useConnectFlow({ client, brand, notify, onChanged, onClose }: ConnectFlowDeps) {
  const [phase, setPhase] = useState<ConnectPhase>({ kind: 'browse' })
  const [error, setError] = useState<string | null>(null)
  const [errorLink, setErrorLink] = useState<ErrorLink | null>(null)
  const [busy, setBusy] = useState(false)
  const [progress, setProgress] = useState<string | null>(null)
  const [leaving, setLeaving] = useState(false)
  const [selectedTools, setSelectedTools] = useState<ReadonlySet<string>>(new Set())
  const [selectedGroups, setSelectedGroups] = useState<ReadonlySet<string>>(new Set())
  const [hasSource, setHasSource] = useState(false)
  const sourceId = useRef<string | null>(null)
  const nameOverride = useRef<string | null>(null)
  const epoch = useRef(0)

  const abandonable = hasSource && (phase.kind === 'oauth-manual' || phase.kind === 'form')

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
    epoch.current += 1
    holdSource(null)
    nameOverride.current = null
    clearError()
    setBusy(false)
    setProgress(null)
    setLeaving(false)
    setSelectedTools(new Set())
    setSelectedGroups(new Set())
    setPhase({ kind: 'browse' })
  }, [clearError, holdSource])

  const choose = useCallback(
    (entry: CatalogEntry) => {
      holdSource(null)
      nameOverride.current = null
      clearError()
      setPhase({ kind: 'form', entry, failure: null })
    },
    [clearError, holdSource],
  )

  const backToCatalog = useCallback(() => {
    clearError()
    setPhase({ kind: 'browse' })
  }, [clearError])

  const finish = useCallback(
    async (message: string) => {
      notify(message, 'success')
      reset()
      onClose()
      await onChanged()
    },
    [notify, onChanged, onClose, reset],
  )

  const showResult = useCallback(
    async (
      entry: CatalogEntry,
      id: string,
      title: string,
      lines: string[],
      reached: { toolsRegistered: boolean; accessGranted: boolean },
    ) => {
      clearError()
      setPhase({ kind: 'result', entry, sourceId: id, title, lines, ...reached })
      await onChanged()
    },
    [clearError, onChanged],
  )

  const leave = useCallback(
    async (closePanel: boolean, discard: boolean) => {
      const id = sourceId.current
      const from = phase
      reset()
      if (closePanel) onClose()
      if (id === null) return
      if (discard) {
        const name = from.kind === 'browse' ? 'the source' : from.entry.name
        try {
          await client.remove(id)
          notify(`${name} setup was cancelled and the incomplete source removed.`, 'success')
        } catch (e) {
          notify(
            `Couldn't remove the incomplete ${name} source: ${errorMessage(e, 'unknown error')}. It's still in the list.`,
            'error',
          )
        }
      } else {
        const notice = unfinishedNotice(from)
        if (notice) notify(notice, 'success')
      }
      await onChanged()
    },
    [client, notify, onChanged, onClose, phase, reset],
  )

  const dismiss = useCallback(async () => {
    if (busy) return
    if (abandonable && !leaving) {
      setLeaving(true)
      return
    }
    await leave(true, abandonable)
  }, [abandonable, busy, leave, leaving])

  const discard = useCallback(async () => {
    if (busy) return
    await leave(true, abandonable)
  }, [abandonable, busy, leave])

  const settle = useCallback(async () => {
    if (phase.kind === 'browse' && !hasSource) return
    await leave(false, false)
  }, [hasSource, leave, phase.kind])

  const keepEditing = useCallback(() => setLeaving(false), [])

  const createSource = useCallback(
    async (entry: CatalogEntry): Promise<string | null> => {
      const name = nameOverride.current ?? catalogSourceName(entry)
      try {
        return await client.create({
          name,
          transport: entry.transport,
          url: entry.endpoint,
          enabled: true,
          scope: entry.auth_type === 'oauth' ? 'per_user' : 'shared',
          auth_method: entry.auth_type === 'none' ? null : entry.auth_type,
        })
      } catch (e) {
        if (e instanceof ApiError && e.status === 409) {
          nameOverride.current = alternativeName(name)
          showError(
            `A source named "${name}" already exists. Press Connect to add this one as "${nameOverride.current}" instead, or open the existing one from the list to check whether it's the same connection.`,
          )
          return null
        }
        throw e
      }
    },
    [client, showError],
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
      const run = epoch.current
      const stale = () => run !== epoch.current
      clearError()
      setLeaving(false)
      setBusy(true)
      try {
        if (sourceId.current === null) {
          const created = await createSource(entry)
          if (stale()) {
            if (created) await client.remove(created).catch(() => undefined)
            return
          }
          if (created === null) return
          holdSource(created)
        }
        const id = sourceId.current as string

        if (entry.auth_type === 'bearer') {
          await client.setSecret(id, secret)
          if (stale()) return
        }

        if (entry.auth_type === 'oauth') {
          try {
            await client.registerOAuthClient(id)
          } catch (e) {
            if (stale()) return
            const manual = oauthDiscoveryDetail(e)
            if (manual) {
              setPhase({ kind: 'oauth-manual', entry, detail: manual })
              return
            }
            const reason = withoutTrailingDot(errorMessage(e, 'unknown error'))
            const failure = `${entry.name}'s OAuth client could not be created: ${reason}. Press Set up sign-in to retry, or Remove and close to delete the incomplete source.`
            setPhase({ kind: 'form', entry, failure })
            showError(failure, isPublicUrlMissing(e) ? SERVER_CONFIG_LINK : null)
            return
          }
          if (stale()) return
          setPhase({ kind: 'oauth-done', entry })
          await onChanged()
          return
        }

        let tools: DiscoveredTool[]
        try {
          tools = await client.introspect(id)
        } catch (e) {
          if (stale()) return
          const reason = withoutTrailingDot(connectionReason(errorMessage(e, 'unknown error')))
          const retry =
            entry.auth_type === 'bearer'
              ? 'Check the token and press Connect to try again'
              : 'Press Connect to try again'
          const failure = `The connection test failed: ${reason}. ${retry}, or Remove and close to delete the incomplete source.`
          setPhase({ kind: 'form', entry, failure })
          showError(failure)
          return
        }
        if (stale()) return
        if (tools.length === 0) {
          await showResult(
            entry,
            id,
            `${entry.name} connected`,
            [
              "It didn't report any tools, so there is nothing to turn on yet.",
              'The source is kept. Open it later if the server starts offering tools.',
            ],
            { toolsRegistered: false, accessGranted: false },
          )
          return
        }
        setSelectedTools(new Set(tools.filter((t) => t.readOnly).map((t) => t.name)))
        setPhase({ kind: 'curation', entry, tools })
      } catch (e) {
        if (!stale()) showError(errorMessage(e, 'Something went wrong.'))
      } finally {
        if (!stale()) setBusy(false)
      }
    },
    [busy, clearError, client, createSource, holdSource, onChanged, phase, showError, showResult],
  )

  const registerTools = useCallback(async () => {
    const id = sourceId.current
    if (busy || phase.kind !== 'curation' || id === null) return
    const { entry } = phase
    const selected = phase.tools.filter((t) => selectedTools.has(t.name))
    const run = epoch.current
    const stale = () => run !== epoch.current
    clearError()
    setBusy(true)
    const skipped: string[] = []
    let attempted = 0
    try {
      if (selected.length === 0) {
        await showResult(
          entry,
          id,
          `${entry.name} connected`,
          [
            'No tools are turned on yet, so nobody can use it.',
            'Open the source to turn tools on whenever you are ready.',
          ],
          { toolsRegistered: false, accessGranted: false },
        )
        return
      }
      for (const tool of selected) {
        setProgress(`Registering ${attempted + 1} of ${selected.length}…`)
        try {
          await client.registerTool(id, tool)
        } catch (e) {
          if (stale()) return
          if (e instanceof ApiError && e.status === 409 && e.detail === 'tool_id_exists') {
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
        showError(
          `None of the selected tools could be registered: ${skipped.join(', ')} use names ${brand} reserves for its own tools.`,
        )
        return
      }
      setPhase({ kind: 'grant', entry, registered: selected.length - skipped.length, skipped })
    } catch (e) {
      if (stale()) return
      const registered = attempted - skipped.length
      showError(
        `Registered ${registered} of ${selected.length} tools, then it failed: ${withoutTrailingDot(errorMessage(e, 'unknown error'))}. Press Continue to try the rest.`,
      )
    } finally {
      if (!stale()) {
        setBusy(false)
        setProgress(null)
      }
    }
  }, [brand, busy, clearError, client, phase, selectedTools, showError, showResult])

  const grant = useCallback(async () => {
    const id = sourceId.current
    const groupIds = [...selectedGroups]
    if (busy || phase.kind !== 'grant' || id === null) return
    if (groupIds.length === 0) {
      showError('Pick at least one group, or skip for now.')
      return
    }
    const { entry } = phase
    const run = epoch.current
    const stale = () => run !== epoch.current
    clearError()
    setBusy(true)
    try {
      let adminOnly = 0
      for (const groupId of groupIds) {
        const outcome = await client.grant(id, groupId)
        if (stale()) return
        adminOnly = Math.max(adminOnly, outcome.adminOnly)
      }
      const lines = [
        `${plural(phase.registered, 'tool')} registered and shared with ${plural(groupIds.length, 'group')}.`,
      ]
      if (adminOnly > 0) {
        lines.push(
          `${plural(adminOnly, 'write tool')} stay${adminOnly === 1 ? 's' : ''} admin-only until you allow ${adminOnly === 1 ? 'it' : 'them'} one by one from the source's page.`,
        )
      }
      if (phase.skipped.length > 0) {
        lines.push(
          `${phase.skipped.join(', ')} ${phase.skipped.length === 1 ? 'was' : 'were'} not registered because ${brand} reserves ${phase.skipped.length === 1 ? 'that name' : 'those names'}.`,
        )
      }
      await showResult(entry, id, `${entry.name} connected`, lines, {
        toolsRegistered: true,
        accessGranted: true,
      })
    } catch (e) {
      if (!stale()) showError(errorMessage(e, 'Could not grant access.'))
    } finally {
      if (!stale()) setBusy(false)
    }
  }, [brand, busy, clearError, client, phase, selectedGroups, showError, showResult])

  const skipGrant = useCallback(async () => {
    const id = sourceId.current
    if (busy || phase.kind !== 'grant' || id === null) return
    await showResult(
      phase.entry,
      id,
      `${phase.entry.name} connected`,
      [
        `${plural(phase.registered, 'tool')} registered, but no group can use ${phase.entry.name} yet.`,
        "Open the source to give a group access when you're ready.",
      ],
      { toolsRegistered: true, accessGranted: false },
    )
  }, [busy, phase, showResult])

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
      const run = epoch.current
      const stale = () => run !== epoch.current
      clearError()
      setLeaving(false)
      setBusy(true)
      try {
        await client.setOAuthClient(id, body)
        if (stale()) return
        setPhase({ kind: 'oauth-done', entry })
        await onChanged()
      } catch (e) {
        if (!stale()) showError(errorMessage(e, 'Could not save the OAuth client.'))
      } finally {
        if (!stale()) setBusy(false)
      }
    },
    [busy, clearError, client, onChanged, phase, showError],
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
    await finish(`${phase.entry.name} is set up. Each person connects their own account.`)
  }, [finish, phase])

  return {
    phase,
    error,
    errorLink,
    busy,
    progress,
    leaving,
    abandonable,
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
    discard,
    keepEditing,
    settle,
  }
}
