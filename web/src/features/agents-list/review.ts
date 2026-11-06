import type { Fact } from '../../patterns'
import { formatUsd } from '../../patterns/numberFormat'
import { modelName } from '../admin-server-config/copy'
import type { AgentRun } from './api'

export type RunReview = NonNullable<AgentRun['review']>

const sentBack = (review: RunReview) => review.verdicts[0] === 'revise'

export function reviewNote(review: RunReview): string | null {
  const missed = review.status === 'failed' ? 'review failed' : 'review skipped'
  if (review.revised) {
    if (review.status !== 'reviewed') return `Revised, ${missed}`
    return review.verdicts[1] === 'revise'
      ? 'Revised, flagged again by review'
      : 'Revised after review'
  }
  if (sentBack(review)) return 'Sent back by review'
  if (review.status === 'reviewed') return null
  return review.status === 'failed' ? 'Review failed' : 'Review skipped'
}

export function reviewOutcome(review: RunReview): string {
  const missed = review.status === 'failed' ? 'failed' : 'was skipped'
  if (!sentBack(review)) {
    return review.status === 'reviewed'
      ? 'Approved the answer.'
      : `The review ${missed}, so the answer was delivered unreviewed.`
  }
  if (!review.revised) {
    return 'Sent the answer back, but the revision could not finish, so the first answer was delivered.'
  }
  if (review.status !== 'reviewed') {
    return `Sent the answer back once. The review of the revised answer ${missed}, so it was delivered unreviewed.`
  }
  if (review.verdicts[1] === 'revise') {
    return 'Sent the answer back once and flagged the revised answer too; it was delivered as revised.'
  }
  if (review.verdicts[1] === 'approve') {
    return 'Sent the answer back once, then approved the revised answer.'
  }
  return 'Sent the answer back once; the revised answer was delivered.'
}

export function reviewFacts(review: RunReview, took: string | null): Fact[] {
  const cost = review.cost_usd
  return [
    { label: 'Review', value: reviewOutcome(review) },
    ...(review.reviewer
      ? [{ label: 'Reviewer', value: modelName(review.reviewer), title: review.reviewer }]
      : []),
    ...(cost > 0 ? [{ label: 'Review cost', value: formatUsd(cost, cost < 0.01 ? 4 : 2) }] : []),
    ...(took ? [{ label: 'Review time', value: took }] : []),
  ]
}
