import { ActivityList, Note, relativeAgo } from '../../patterns'
import { runMark } from './runs'
import type { FormReceipt } from './types'

export function FormReceipts({
  receipts,
  failed,
}: {
  receipts: FormReceipt[] | undefined
  failed: boolean
}) {
  if (failed) {
    return (
      <Note tone="warn" heading="Your submissions could not be loaded">
        Reload the page to try again. Submitting still works.
      </Note>
    )
  }
  if (receipts === undefined) return <Note tone="neutral">Loading your submissions…</Note>
  if (receipts.length === 0) {
    return <Note tone="neutral">You have not submitted this form yet.</Note>
  }
  return (
    <ActivityList
      label="Your submissions"
      items={receipts.map((receipt) => {
        const mark = runMark({ state: receipt.state ?? 'queued', cancel_requested_at: null })
        return {
          id: receipt.run_id,
          tone: mark.tone,
          title: 'Submission',
          context: receipt.run_id,
          when: receipt.submitted_at ? relativeAgo(receipt.submitted_at) : undefined,
          outcome: mark.label,
          outcomeTone: mark.tone,
        }
      })}
    />
  )
}
