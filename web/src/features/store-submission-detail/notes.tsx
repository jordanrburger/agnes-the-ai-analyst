import { Note } from '../../patterns'
import { elapsedLabel } from './format'
import { useNow } from './hooks'
import type { StoreSubmissionAdminItem } from './types'

export function PendingBanner({
  sub,
  guardrailsLlmReady,
}: {
  sub: StoreSubmissionAdminItem
  guardrailsLlmReady: boolean
}) {
  const now = useNow(1000)
  if (sub.status !== 'pending_inline' && sub.status !== 'pending_llm') return null
  return (
    <Note tone="warn" id="subdet-pending">
      {guardrailsLlmReady ? (
        <span className="subdet-pending-body">
          <span className="subdet-spinner" aria-hidden="true" />
          <span>
            <strong>Review in progress</strong> — checks running against the bundle. Page
            auto-refreshes when verdict lands.
          </span>
          <span className="subdet-elapsed">{elapsedLabel(sub.updated_at, now)}</span>
        </span>
      ) : (
        <span>
          <strong>Waiting for admin action</strong> — no LLM provider is configured, so the
          automated review cannot run. Override to publish manually, or configure an API key and use{' '}
          <em>Retry review</em>.
        </span>
      )}
    </Note>
  )
}
