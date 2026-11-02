import { Button } from '@keboola/design'
import { useState } from 'react'
import { StateView } from '../../patterns'
import type { UseArtifactSharing } from './useArtifactSharing'

export function SharingSummary({ sharing }: { sharing: UseArtifactSharing }) {
  const [copyMessage, setCopyMessage] = useState<{
    text: string
    access: string
    dirty: boolean
  } | null>(null)
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(sharing.savedUrl)
      setCopyMessage({
        text: `Link copied. Current access: ${sharing.savedSummary}.${sharing.dirty ? ' Your sharing changes are not saved.' : ''}`,
        access: sharing.savedSummary,
        dirty: sharing.dirty,
      })
    } catch {
      setCopyMessage({
        text: 'Could not copy the link. Try again.',
        access: sharing.savedSummary,
        dirty: sharing.dirty,
      })
    }
  }
  return (
    <div className="tw:flex tw:flex-col tw:gap-2 tw:text-sm">
      <p className="tw:m-0 tw:text-xs tw:font-semibold tw:uppercase tw:text-muted-foreground">
        {sharing.dirty ? 'Current access · saved' : 'Current access'}
      </p>
      {sharing.loading && !sharing.saved ? (
        <StateView state="loading" message="Loading access…" />
      ) : (
        <p className="tw:m-0 tw:font-semibold">{sharing.savedSummary}</p>
      )}
      {sharing.savedUrl && (
        <Button
          variant="secondary"
          size="small"
          disabled={sharing.busy}
          disabledReason={sharing.saved ? undefined : 'Sharing is still loading.'}
          onClick={() => void copy()}
        >
          Copy link
        </Button>
      )}
      {sharing.dirty && (
        <p className="tw:m-0 tw:text-muted-foreground">
          The link uses saved access until you save sharing.
        </p>
      )}
      {copyMessage &&
        copyMessage.access === sharing.savedSummary &&
        copyMessage.dirty === sharing.dirty && (
          <p role="status" className="tw:m-0">
            {copyMessage.text}
          </p>
        )}
    </div>
  )
}
