import { Button } from '@keboola/design'
import { useState } from 'react'
import type { ArtifactsApi } from './artifactsApi'
import { revertShares, roleLabel, type ShareChange, type ShareEntry } from './shareChangeResult'

const CHANGED_SINCE = 'Sharing changed since. Change it in the artifact’s Share dialog.'
const UNDO_FAILED = 'Could not undo. Try again, or change it in the artifact’s Share dialog.'

const transition = (entry: ShareEntry): string =>
  entry.before === null
    ? roleLabel(entry.after)
    : `${roleLabel(entry.before)} → ${roleLabel(entry.after)}`

export const ShareChangeCard = ({
  change,
  artifacts,
}: {
  change: ShareChange
  artifacts: ArtifactsApi
}) => {
  const [undone, setUndone] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const entries = [...change.groups, ...change.users]

  const undo = async () => {
    setBusy(true)
    setError(null)
    try {
      const body = revertShares(await artifacts.shares(change.artifactId), change)
      if (body === 'changed') {
        setError(CHANGED_SINCE)
        return
      }
      await artifacts.setShares(change.artifactId, body)
      setUndone(true)
    } catch {
      setError(UNDO_FAILED)
    } finally {
      setBusy(false)
    }
  }

  return (
    <section
      aria-label="Sharing changed in this conversation"
      className="tw:border tw:border-border tw:bg-card"
      style={{ borderRadius: 'var(--ds-radius-card)' }}
    >
      <div className="tw:flex tw:flex-wrap tw:items-center tw:justify-between tw:gap-3 tw:p-3">
        <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-0.5">
          <span className="tw:text-sm tw:font-medium">
            {undone ? 'Sharing change undone' : 'Sharing changed'}
          </span>
          <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-0.5 tw:p-0">
            {entries.map((entry) => (
              <li key={entry.key} className="tw:text-sm tw:text-muted-foreground tw:wrap-anywhere">
                {entry.label} · {undone ? roleLabel(entry.before) : transition(entry)}
              </li>
            ))}
          </ul>
          {error && <span className="tw:text-sm tw:text-destructive">{error}</span>}
        </div>
        {!undone && (
          <Button
            variant="invisible"
            size="small"
            disabled={busy}
            title="Put the earlier sharing back."
            onClick={() => void undo()}
          >
            Undo
          </Button>
        )}
      </div>
    </section>
  )
}
