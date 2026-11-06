import { AppLink } from '../../patterns/AppLink'
import { Button, PasswordInput } from '@keboola/design'
import { Markdown } from '../../patterns/markdown'
import { useState } from 'react'
import { ConfirmAction } from '../../patterns'
import type { ConnectionSource, MyConnectionsApi } from './api'
import { formatAbsolute } from '../../patterns/timeFormat'

type Status = { text: string; tone?: 'ok' | 'error' }
type Pending = 'remove' | 'disconnect' | null

const STATUS_CLASS = {
  ok: 'tw:text-success',
  error: 'tw:text-destructive',
} as const

const CONFIRM = {
  remove: {
    title: 'Remove your token for this source?',
    confirmLabel: 'Remove',
    busyLabel: 'Removing…',
    failed: 'Remove failed',
  },
  disconnect: {
    title: 'Disconnect your OAuth connection for this source?',
    confirmLabel: 'Disconnect',
    busyLabel: 'Disconnecting…',
    failed: 'Disconnect failed',
  },
} as const

const when = (iso: string) => formatAbsolute(iso) || iso

export type ConnectOrigin = 'connections' | 'library' | 'home'

export function authorizeHref(id: string, origin: ConnectOrigin = 'connections'): string {
  const href = `/api/mcp/sources/${encodeURIComponent(id)}/oauth/authorize`
  return origin === 'connections' ? href : `${href}?origin=${origin}`
}

export function ConnectLink({
  href,
  label,
  name,
  variant = 'primary',
  size,
}: {
  href: string
  label: string
  name?: string
  variant?: 'primary' | 'secondary'
  size?: 'small'
}) {
  return (
    <Button asChild variant={variant} size={size}>
      <AppLink href={href} aria-label={name ? `${label} ${name}` : undefined}>
        {label}
      </AppLink>
    </Button>
  )
}

function setupText(source: ConnectionSource): string {
  return source.has_secret
    ? 'You are connected, but your administrator has not enabled any actions yet.'
    : 'Your administrator has not enabled any actions yet.'
}

function ToolsHint({ source, isAdmin }: { source: ConnectionSource; isAdmin: boolean }) {
  const setupIncomplete =
    !source.source_has_tools ||
    (source.has_tools && source.has_secret && source.access_level === null)
  if (setupIncomplete)
    return (
      <p className="tw:text-sm tw:text-muted-foreground">
        {setupText(source)}
        {isAdmin && (
          <>
            {' '}
            <AppLink href={`/admin/mcp-sources/${encodeURIComponent(source.id)}`}>
              Open the admin page
            </AppLink>{' '}
            to enable them.
          </>
        )}
      </p>
    )
  if (!source.has_tools)
    return (
      <p className="tw:text-sm tw:text-muted-foreground">
        This connection is no longer available to you. Your sign-in is kept here so you can remove
        it; ask your administrator to restore access.
      </p>
    )
  return null
}

export interface ConnectionSignInProps {
  source: ConnectionSource
  brand: string
  isAdmin: boolean
  client: MyConnectionsApi
  onChanged: () => Promise<unknown>
  origin?: ConnectOrigin
}

export function ConnectionSignIn({
  source,
  brand,
  isAdmin,
  client,
  onChanged,
  origin = 'connections',
}: ConnectionSignInProps) {
  const [token, setToken] = useState('')
  const [status, setStatus] = useState<Status>({ text: '' })
  const [pending, setPending] = useState<Pending>(null)
  const [busy, setBusy] = useState(false)
  const oauth = source.auth_kind === 'oauth'

  const run = async (work: () => Promise<void>) => {
    setBusy(true)
    try {
      await work()
    } catch {
      setStatus({ text: 'Network error.', tone: 'error' })
    } finally {
      setBusy(false)
    }
  }

  const save = () =>
    run(async () => {
      if (!token) {
        setStatus({ text: 'Enter your token first.', tone: 'error' })
        return
      }
      setStatus({ text: 'Saving…' })
      const code = await client.saveSecret(source.id, token)
      if (code !== 204) {
        setStatus({ text: `Save failed (${code}).`, tone: 'error' })
        return
      }
      setToken('')
      setStatus({ text: 'Token saved.', tone: 'ok' })
      await onChanged()
    })

  const test = () =>
    run(async () => {
      setStatus({ text: 'Testing…' })
      const outcome = await client.testSecret(source.id)
      setStatus({ text: outcome.message, tone: outcome.ok ? 'ok' : 'error' })
    })

  const confirm = (kind: 'remove' | 'disconnect') =>
    run(async () => {
      setStatus({ text: CONFIRM[kind].busyLabel })
      const code =
        kind === 'remove'
          ? await client.removeSecret(source.id)
          : await client.disconnect(source.id)
      setPending(null)
      if (code !== 204) {
        setStatus({ text: `${CONFIRM[kind].failed} (${code}).`, tone: 'error' })
        return
      }
      setStatus({ text: '' })
      await onChanged()
    })

  const canTest = source.has_secret && source.can_act

  return (
    <>
      <div className="tw:flex tw:flex-col tw:gap-2">
        {source.connect_hint && (
          <div className="tw:text-sm tw:text-muted-foreground">
            <Markdown>{source.connect_hint}</Markdown>
          </div>
        )}
        <ToolsHint source={source} isAdmin={isAdmin} />
        <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
          {oauth ? (
            <>
              {source.can_act && (
                <ConnectLink
                  href={authorizeHref(source.id, origin)}
                  variant={source.has_secret ? 'secondary' : 'primary'}
                  label={
                    source.stored
                      ? 'Reconnect'
                      : `Connect with ${source.display_name || source.name}`
                  }
                />
              )}
              {canTest && (
                <Button type="button" variant="secondary" disabled={busy} onClick={test}>
                  Test
                </Button>
              )}
              {source.stored && (
                <Button
                  type="button"
                  variant="invisible"
                  disabled={busy}
                  onClick={() => setPending('disconnect')}
                >
                  Disconnect
                </Button>
              )}
            </>
          ) : (
            <>
              {source.can_act && (
                <>
                  <div className="tw:flex-1" style={{ minWidth: 200 }}>
                    <PasswordInput
                      value={token}
                      onValueChange={setToken}
                      autoComplete="off"
                      placeholder="Paste your token"
                      aria-label={`Your token for ${source.display_name || source.name}`}
                    />
                  </div>
                  <Button
                    type="button"
                    variant={source.has_secret ? 'secondary' : 'primary'}
                    disabled={busy}
                    onClick={save}
                  >
                    {source.has_secret ? 'Replace token' : 'Connect'}
                  </Button>
                </>
              )}
              {canTest && (
                <Button type="button" variant="secondary" disabled={busy} onClick={test}>
                  Test
                </Button>
              )}
              {source.has_secret && (
                <Button
                  type="button"
                  variant="invisible"
                  disabled={busy}
                  onClick={() => setPending('remove')}
                >
                  Remove
                </Button>
              )}
            </>
          )}
        </div>
        {oauth && source.expires_at && (
          <p className="tw:text-xs tw:text-muted-foreground">
            Token expires {when(source.expires_at)}
          </p>
        )}
        {source.updated_at && (
          <p className="tw:text-xs tw:text-muted-foreground">Updated {when(source.updated_at)}</p>
        )}
        <p
          role="status"
          style={{ minHeight: 18 }}
          className={`tw:text-sm ${status.tone ? STATUS_CLASS[status.tone] : 'tw:text-muted-foreground'}`}
        >
          {status.text}
        </p>
      </div>
      {pending && (
        <ConfirmAction
          open
          title={CONFIRM[pending].title}
          body={`${brand} stops using it. To fully revoke it, revoke it in the upstream system.`}
          confirmLabel={CONFIRM[pending].confirmLabel}
          busyLabel={CONFIRM[pending].busyLabel}
          busy={busy}
          tone="danger"
          onCancel={() => setPending(null)}
          onConfirm={() => void confirm(pending)}
        />
      )}
    </>
  )
}
