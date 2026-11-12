import { AppLink } from '../../patterns/AppLink'
import { Button } from '@keboola/design'
import { useState } from 'react'
import { ConfirmAction } from '../../patterns'
import type { MyConnectionsApi, SourceCredential } from './api'

type Status = { text: string; error?: boolean }

export function sourceConnectHref(connection: string): string {
  return `/api/source-credentials/${encodeURIComponent(connection)}/connect`
}

export function SourceCredentialSignIn({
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
    <div id={`source-cred-${credential.connection}`}>
      <div className="tw:flex tw:flex-col tw:gap-2">
        <p className="tw:text-sm tw:text-muted-foreground">
          You will sign in with your own Google account. {brand} reads BigQuery as you, with your
          own permissions.
        </p>
        {credential.required && !credential.connected && (
          <p className="tw:text-sm tw:text-muted-foreground">
            BigQuery queries are refused until you connect: each person reads only the data their
            own Google account may see.
          </p>
        )}
        {credential.display_key && (
          <p className="tw:text-sm tw:text-muted-foreground">Account: {credential.display_key}</p>
        )}
        <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
          <Button asChild variant={credential.connected ? 'secondary' : 'primary'}>
            <AppLink href={sourceConnectHref(credential.connection)}>
              {credential.stored ? 'Reconnect' : 'Connect Google account'}
            </AppLink>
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
        </div>
        {credential.updated_at && (
          <p className="tw:text-xs tw:text-muted-foreground">Updated {credential.updated_at}</p>
        )}
        <p
          role="status"
          style={{ minHeight: 18 }}
          className={`tw:text-sm ${status.error ? 'tw:text-destructive' : 'tw:text-muted-foreground'}`}
        >
          {status.text}
        </p>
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
    </div>
  )
}
