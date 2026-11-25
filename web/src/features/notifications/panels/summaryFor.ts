import type { NotificationItem } from '../api'
import { bodyParts } from './panelFor'

export interface SummaryAction {
  label: string
  href: string
}

export interface SummaryView {
  headline: string
  detail: string | null
  action: SummaryAction | null
}

type SummaryItem = Pick<NotificationItem, 'kind' | 'title' | 'body' | 'url'>

const ACTION_LABELS: Record<string, string> = {
  agent_shared_with_you: 'Start a conversation',
  agent_share_decision: 'Open agent',
  agent_share_declined: 'Change sharing',
  agent_share_changed: 'Open agent',
  agent_transferred: 'Open agent',
  template_shared_with_you: 'Open template',
  template_share_decision: 'Open template',
  template_share_declined: 'Change sharing',
  artifact_watch: 'Open the chat',
  chat_approval: 'Open the chat',
  chat_question: 'Open the chat',
  store_submission: 'Open the store',
  store_verification: 'Open the store',
  artifact_mention: 'Open the document',
  artifact_share: 'Open',
}

const STORE_HOME = '/marketplace'

function actionFor(item: SummaryItem): SummaryAction | null {
  const label = ACTION_LABELS[item.kind]
  if (item.url) return { label: label ?? 'Open page', href: item.url }
  if (item.kind === 'store_submission') return { label: 'Open the store', href: STORE_HOME }
  return null
}

const TITLED_KINDS = new Set(['chat_approval', 'chat_question', 'certified_query_recertified'])

export function summaryFor(item: SummaryItem): SummaryView {
  if (TITLED_KINDS.has(item.kind)) {
    return { headline: item.title, detail: item.body ?? null, action: actionFor(item) }
  }
  const { event, details } = bodyParts(item.body)
  return {
    headline: event || item.title,
    detail: details.length > 0 ? details.join(' · ') : null,
    action: actionFor(item),
  }
}
