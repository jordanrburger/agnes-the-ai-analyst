import { DotsLoader } from '@keboola/design'
import { Note } from '../../patterns'
import { elapsedLabel } from './format'
import { useNow } from './hooks'
import type { StoreSubmissionAdminItem, StoreSubmissionDetailResponse } from './types'

export function PendingBanner({
  sub,
  reviewState,
}: {
  sub: StoreSubmissionAdminItem
  reviewState: StoreSubmissionDetailResponse['review_state']
}) {
  const now = useNow(1000)
  if (sub.status !== 'pending_inline' && sub.status !== 'pending_llm') return null
  return (
    <Note tone="warn" id="subdet-pending">
      {reviewState !== 'held' ? (
        <span>
          <DotsLoader />{' '}
          <span>
            <strong>Review in progress</strong> — checks running against the bundle. Page
            auto-refreshes when verdict lands.
          </span>{' '}
          <span>{elapsedLabel(sub.updated_at, now)}</span>
        </span>
      ) : (
        <span>
          <strong>Waiting for admin action</strong> — no review is running for this submission: it
          was held because no LLM provider was ready. Override to publish manually, or make sure an
          API key is configured and use <em>Retry review</em>.
        </span>
      )}
    </Note>
  )
}
