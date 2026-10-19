import { Badge, Button, Markdown, PasswordInput } from '@keboola/design'
import { useState } from 'react'
import { ConfirmAction } from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import { McpIcon } from '../mcp-sources/McpIcon'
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

export type ConnectOrigin = 'connections' | 'library'

export function authorizeHref(id: string, origin: ConnectOrigin = 'connections'): string {
  const href = `/api/mcp/sources/${encodeURIComponent(id)}/oauth/authorize`
  return origin === 'connections' ? href : `${href}?origin=${origin}`
}

function Pill({ source }: { source: ConnectionSource }) {
  if (source.has_secret)
    return (
      <Badge variant="pill" color="green-inverse">
        Connected
      </Badge>
    )
  return (
    <Badge variant="pill" color="amber-inverse">
      {source.stored ? 'Sign-in expired' : 'Sign in needed'}
    </Badge>
  )
}

function ToolsHint({ source, isAdmin }: { source: ConnectionSource; isAdmin: boolean }) {
  if (!source.source_has_tools)
    return (
      <p className="tw:text-sm tw:text-muted-foreground">
        No tools are enabled for this source yet
        {isAdmin && (
          <>
            {' — '}
            <a href={`/admin/mcp-sources/${encodeURIComponent(source.id)}`}>
              open the admin page
            </a>{' '}
            to introspect and grant them
          </>
        )}
        .
      </p>
    )
  if (!source.has_tools)
    return (
      <p className="tw:text-sm tw:text-muted-foreground">
        You no longer have access to this source&apos;s tools. Your stored credential is kept here
        so you can remove it; ask an admin to restore access.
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

export function ConnectionCard(props: ConnectionSignInProps) {
  const { source, brand } = props
  return (
    <SectionCard
      id={`source-${source.id}`}
      title={source.name}
      leading={<McpIcon slug={source.catalog_slug} name={source.name} size={32} />}
      badges={<Pill source={source} />}
      meta={
        source.auth_kind === 'oauth'
          ? `Sign in with your own account — ${brand} calls this source as you`
          : `Uses your personal token — ${brand} calls this source as you`
      }
    >
      <ConnectionSignIn {...props} />
    </SectionCard>
  )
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
  const dates = [
    oauth && source.expires_at && !source.has_secret
      ? `Expired ${when(source.expires_at)}`
      : null,
    source.updated_at ? `Updated ${when(source.updated_at)}` : null,
  ].filter((d): d is string => d !== null)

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
                <Button asChild variant={source.has_secret ? 'secondary' : 'primary'}>
                  <a href={authorizeHref(source.id, origin)}>
                    {source.stored ? 'Reconnect' : `Connect with ${source.name}`}
                  </a>
                </Button>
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
                      aria-label={`Your token for ${source.name}`}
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
          <span
            role="status"
            className={`tw:text-sm ${status.tone ? STATUS_CLASS[status.tone] : 'tw:text-muted-foreground'}`}
          >
            {status.text}
          </span>
        </div>
        {dates.length > 0 && (
          <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">{dates.join(' · ')}</p>
        )}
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
