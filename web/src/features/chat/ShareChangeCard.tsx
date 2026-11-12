import { ButtonInline, Card } from '@keboola/design'
import { useState } from 'react'
import { AppLink, Note, formatTimestamp } from '../../patterns'
import { ArtifactCallError, type ArtifactsApi } from './artifactsApi'
import {
  endChanged,
  levelChanged,
  revertShares,
  roleLabel,
  type ShareChange,
  type ShareEntry,
} from './shareChangeResult'

type Failure = 'changed' | 'failed' | null

const endLabel = (value: string | null): string =>
  value === null ? 'No end date' : `Ends ${formatTimestamp(value, { mode: 'absolute' })}`

const roleTransition = (entry: ShareEntry): string =>
  entry.before === null
    ? roleLabel(entry.after)
    : `${roleLabel(entry.before)} → ${roleLabel(entry.after)}`

const joined = (...parts: (string | null)[]): string => parts.filter(Boolean).join(' · ')

const transition = (entry: ShareEntry): string =>
  joined(
    levelChanged(entry) ? roleTransition(entry) : null,
    endChanged(entry) ? `${endLabel(entry.endsBefore)} → ${endLabel(entry.endsAfter)}` : null,
  )

const restored = (entry: ShareEntry): string =>
  levelChanged(entry) && entry.before === null
    ? roleLabel(null)
    : joined(
        levelChanged(entry) ? roleLabel(entry.before) : null,
        endChanged(entry) ? endLabel(entry.endsBefore) : null,
      )

export const ShareChangeCard = ({
  change,
  artifacts,
}: {
  change: ShareChange
  artifacts: ArtifactsApi
}) => {
  const [undone, setUndone] = useState(false)
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<Failure>(null)
  const entries = [...change.groups, ...change.users]
  const sharingHref = `/artifacts/${encodeURIComponent(change.artifactId)}`

  const undo = async () => {
    setBusy(true)
    setFailure(null)
    try {
      const body = revertShares(await artifacts.shares(change.artifactId), change)
      if (body === 'changed') {
        setFailure('changed')
        return
      }
      await artifacts.setShares(change.artifactId, body)
      setUndone(true)
    } catch (error) {
      setFailure(error instanceof ArtifactCallError && error.status === 409 ? 'changed' : 'failed')
    } finally {
      setBusy(false)
    }
  }

  return (
    <section
      aria-label="Sharing changed in this conversation"
      className="tw:flex tw:flex-col tw:gap-2"
    >
      <Card
        bordered
        padding="small"
        className="tw:flex-row tw:flex-wrap tw:items-center tw:justify-between tw:gap-3"
      >
        <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-0.5">
          <span className="tw:text-sm tw:font-medium">
            {undone ? 'Sharing change undone' : 'Sharing changed'}
          </span>
          <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-0.5 tw:p-0">
            {entries.map((entry) => (
              <li key={entry.key} className="tw:text-sm tw:text-muted-foreground tw:wrap-anywhere">
                {entry.label} · {undone ? restored(entry) : transition(entry)}
              </li>
            ))}
          </ul>
        </div>
        <div className="tw:flex tw:items-center tw:gap-3">
          <AppLink href={sharingHref} external className="tw:text-sm">
            Open artifact
          </AppLink>
          {!undone && change.restorable && failure !== 'changed' && (
            <ButtonInline
              color="link"
              disabled={busy}
              title="Put the earlier sharing back."
              onClick={() => void undo()}
            >
              Undo
            </ButtonInline>
          )}
        </div>
      </Card>
      {failure === 'changed' && (
        <Note tone="neutral">
          Sharing changed since, so Undo left it alone. Change it in the artifact’s Share dialog.
        </Note>
      )}
      {failure === 'failed' && (
        <Note
          tone="neutral"
          icon="danger"
          actions={[{ label: 'Retry', onClick: () => void undo() }]}
        >
          Could not undo the sharing change.
        </Note>
      )}
    </section>
  )
}
