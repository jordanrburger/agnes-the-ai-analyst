import { Button, Link } from '@keboola/design'
import { AppLink } from '../../patterns/AppLink'
import { ExternalLink } from '@keboola/design/icons'
import { useCallback, useState } from 'react'
import { ArtifactPreviewFrame } from './ArtifactPreviewFrame'
import {
  RESTORE_ERROR,
  resultMeta,
  TRASH_ERROR,
  type ArtifactResultItem,
  type Lifecycle,
} from './artifactResult'
import type { ArtifactsApi } from './artifactsApi'

export const ArtifactCard = ({
  artifact,
  artifacts,
  undoable,
}: {
  artifact: ArtifactResultItem
  artifacts: ArtifactsApi
  undoable: boolean
}) => {
  const [lifecycle, setLifecycle] = useState<Lifecycle>('live')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [mount, setMount] = useState(0)
  const markGone = useCallback(() => setLifecycle('gone'), [])

  const run = async (action: () => Promise<void>, next: Lifecycle, failure: string) => {
    setBusy(true)
    setError(null)
    try {
      await action()
      setLifecycle(next)
      if (next === 'live') setMount((key) => key + 1)
    } catch {
      setError(failure)
    } finally {
      setBusy(false)
    }
  }

  const live = lifecycle === 'live'
  return (
    <section
      aria-label={`Artifact ${artifact.title}`}
      className="tw:overflow-hidden tw:border tw:border-border tw:bg-card"
      style={{ borderRadius: 'var(--ds-radius-card)' }}
    >
      {artifact.created && live && (
        <ArtifactPreviewFrame
          key={mount}
          artifact={artifact}
          artifacts={artifacts}
          onGone={markGone}
        />
      )}
      <div className="tw:flex tw:flex-wrap tw:items-center tw:justify-between tw:gap-3 tw:p-3">
        <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-0.5">
          <Link href={artifact.url} target="_blank" rel="noopener">
            {artifact.title}
          </Link>
          <span className="tw:text-sm tw:text-muted-foreground">
            {resultMeta(artifact, lifecycle)}
          </span>
          {error && <span className="tw:text-sm tw:text-destructive">{error}</span>}
        </div>
        <div className="tw:flex tw:items-center tw:gap-2">
          {live && (
            <Button asChild variant="secondary" size="small">
              <AppLink href={artifact.url} target="_blank" rel="noopener">
                <ExternalLink aria-hidden size={16} />
                Open
              </AppLink>
            </Button>
          )}
          {live && artifact.created && undoable && (
            <Button
              variant="invisible"
              size="small"
              disabled={busy}
              title="Move it to the trash. You can restore it."
              onClick={() => void run(() => artifacts.trash(artifact.id), 'undone', TRASH_ERROR)}
            >
              Undo
            </Button>
          )}
          {live && !artifact.created && (
            <Button asChild variant="invisible" size="small">
              <AppLink
                href={`/artifacts/${encodeURIComponent(artifact.id)}#pd-versions`}
                target="_blank"
                rel="noopener"
              >
                Versions
              </AppLink>
            </Button>
          )}
          {lifecycle === 'undone' && (
            <Button
              variant="secondary"
              size="small"
              disabled={busy}
              onClick={() => void run(() => artifacts.restore(artifact.id), 'live', RESTORE_ERROR)}
            >
              Restore
            </Button>
          )}
        </div>
      </div>
    </section>
  )
}
