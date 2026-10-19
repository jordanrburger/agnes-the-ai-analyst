import { Badge, Button } from '@keboola/design'
import { useState } from 'react'
import { ConfirmAction, Timestamp } from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import { McpIcon } from '../mcp-sources/McpIcon'
import type { MyConnectionsApi, SourceCredential } from './api'

type Status = { text: string; error?: boolean }

export function sourceConnectHref(connection: string): string {
  return `/api/source-credentials/${encodeURIComponent(connection)}/connect`
}

function Pill({ credential }: { credential: SourceCredential }) {
  if (credential.connected)
    return (
      <Badge variant="pill" color="green-inverse">
        Connected
      </Badge>
    )
  return (
    <Badge variant="pill" color="amber-inverse">
      {credential.stored ? 'Sign-in expired' : 'Sign in needed'}
    </Badge>
  )
}

export function SourceCredentialCard({
  credential,
  brand,
  client,
  onChanged,
}: {
  credential: SourceCredential
  brand: string
  client: MyConnectionsApi
  onChanged: () => Promise<unknown>
}) {
  const [status, setStatus] = useState<Status>({ text: '' })
  const [confirming, setConfirming] = useState(false)
  const [busy, setBusy] = useState(false)

  const disconnect = async () => {
    setBusy(true)
    setStatus({ text: 'Disconnecting…' })
    try {
      const code = await client.disconnectSourceCredential(credential.connection)
      setConfirming(false)
      if (code !== 204) {
        setStatus({ text: `Disconnect failed (${code}).`, error: true })
        return
      }
      setStatus({ text: '' })
      await onChanged()
    } catch {
      setConfirming(false)
      setStatus({ text: 'Network error.', error: true })
    } finally {
      setBusy(false)
    }
  }

  return (
    <SectionCard
      id={`source-cred-${credential.connection}`}
      title={credential.label}
      leading={<McpIcon slug="bigquery" name={credential.label} size={32} />}
      badges={<Pill credential={credential} />}
      meta={`Sign in with your own Google account — ${brand} reads BigQuery as you, with your own permissions`}
    >
      <div className="tw:flex tw:flex-col tw:gap-2">
        {credential.required && !credential.connected && (
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            BigQuery queries are refused until you connect: each person reads only the data their
            own Google account may see.
          </p>
        )}
        {credential.display_key && (
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            Account: {credential.display_key}
          </p>
        )}
        <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
          <Button asChild variant={credential.connected ? 'secondary' : 'primary'}>
            <a href={sourceConnectHref(credential.connection)}>
              {credential.stored ? 'Reconnect' : 'Connect Google account'}
            </a>
          </Button>
          {credential.stored && (
            <Button
              type="button"
              variant="invisible"
              disabled={busy}
              onClick={() => setConfirming(true)}
            >
              Disconnect
            </Button>
          )}
          <span
            role="status"
            className={`tw:text-sm ${status.error ? 'tw:text-destructive' : 'tw:text-muted-foreground'}`}
          >
            {status.text}
          </span>
        </div>
        {credential.updated_at && (
          <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
            Updated <Timestamp value={credential.updated_at} />
          </p>
        )}
      </div>
      {confirming && (
        <ConfirmAction
          open
          title="Disconnect your account?"
          body="Queries that need it will be refused until you connect again."
          confirmLabel="Disconnect"
          busyLabel="Disconnecting…"
          busy={busy}
          tone="danger"
          onCancel={() => setConfirming(false)}
          onConfirm={() => void disconnect()}
        />
      )}
    </SectionCard>
  )
}
