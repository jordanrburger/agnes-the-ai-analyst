import { Button, ButtonInline, Card } from '@keboola/design'
import { AppLink, CopyValue, StateView, StatusMark } from '../../patterns'
import { changeHeading, changeStatusBadge, type SettingsChangesClient } from './api'
import { ChangeRows } from './ChangeRows'
import { useSettingsChange } from './useChangeActions'

export function SettingsChangeCard({
  client,
  changeId,
}: {
  client: SettingsChangesClient
  changeId: string
}) {
  const { query, act, stale } = useSettingsChange(client, changeId)
  const row = query.data
  if (!row) {
    return (
      <section aria-label="Settings change">
        <Card bordered padding="small">
          {query.isError ? (
            <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
              This settings change could not be loaded.
            </p>
          ) : (
            <StateView state="loading" message="Loading settings change" />
          )}
        </Card>
      </section>
    )
  }
  const badge = changeStatusBadge(row)
  const revealed = act.data?.revealed ?? row.revealed ?? []
  const busy = act.isPending
  const undoable = row.status === 'applied' && row.undoable !== false
  return (
    <section aria-label={changeHeading(row)}>
      <Card bordered padding="small" className="tw:gap-1.5">
        <div className="tw:flex tw:flex-wrap tw:items-center tw:justify-between tw:gap-x-3 tw:gap-y-1">
          <span className="tw:text-sm tw:font-semibold">{changeHeading(row)}</span>
          <div className="tw:flex tw:items-center tw:gap-3">
            <StatusMark tone={badge.tone} label={badge.label} />
            {undoable && (
              <ButtonInline
                color="link"
                disabled={busy}
                title="Put the earlier settings back."
                onClick={() => act.mutate('undo')}
              >
                Undo
              </ButtonInline>
            )}
          </div>
        </div>
        <ChangeRows rows={row.changes} />
        {row.status === 'pending' && row.reason && (
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{row.reason}</p>
        )}
        {revealed.map((item) =>
          item.secret ? (
            <div key={item.label} className="tw:flex tw:flex-col tw:gap-1">
              <p className="tw:m-0 tw:text-sm">
                {item.label}: copy its address and secret now. The secret is shown once.
              </p>
              {item.url && <CopyValue label="Address" value={item.url} />}
              <CopyValue label="Secret" value={item.secret} secret />
            </div>
          ) : item.url ? (
            <AppLink key={item.label} href={item.url} className="tw:text-sm">
              {item.label}
            </AppLink>
          ) : (
            <p key={item.label} className="tw:m-0 tw:text-sm tw:text-muted-foreground">
              {item.label}
            </p>
          ),
        )}
        {row.status === 'pending' && stale && (
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            Changed since this was proposed. Ask the agent again.
          </p>
        )}
        {row.status === 'pending' && !stale && (
          <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
            <Button
              type="button"
              size="small"
              disabled={busy}
              onClick={() => act.mutate('confirm')}
            >
              Apply change
            </Button>
            <Button
              type="button"
              size="small"
              variant="secondary"
              disabled={busy}
              onClick={() => act.mutate('decline')}
            >
              Decline
            </Button>
          </div>
        )}
      </Card>
    </section>
  )
}
