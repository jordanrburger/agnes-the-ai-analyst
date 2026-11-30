import type { NotificationItem } from '../api'

export type PanelSpec =
  | {
      name: 'mention'
      artifactId: string
      threadId: string | null
      replyId: string | null
      openUrl: string | null
    }
  | { name: 'share'; artifactId: string; openUrl: string | null }
  | { name: 'share_request'; requestId: string }
  | { name: 'ownership_offer'; transferId: string }
  | { name: 'sharing'; agentId: string; kind: 'agent_share_decision' | 'agent_share_changed' }
  | { name: 'declines'; agentId: string }
  | { name: 'agent_shared'; agentId: string }
  | { name: 'review_queue' }
  | { name: 'help_record'; recordId: string }
  | { name: 'capability_evidence'; key: string }
  | { name: 'capability_proposal'; capabilityId: string }
  | { name: 'correction_confirm'; correctionId: string }
  | { name: 'question_ask'; askId: string }
  | { name: 'owner_digest' }
  | { name: 'app_signal'; slug: string; signalId: string }
  | { name: 'agent_flag'; flagId: string }

type PanelItem = Pick<NotificationItem, 'kind' | 'url' | 'target_id'> &
  Partial<Pick<NotificationItem, 'target_type' | 'body'>>

export const SHARE_REQUEST_QUEUE = 'agent_share_requests'
export const REVIEW_QUEUE = 'memory_review'
export const OWNERSHIP_TRANSFER_TARGET = 'artifact_ownership_transfer'
export const QUESTION_ASK_TARGET = 'memory_question_ask'

export function requestsHref(requestId: string): string {
  return `/admin/agents/requests#request-${encodeURIComponent(requestId)}`
}

const APP_VIEW_PATH = /^\/apps\/view\/([^/?#]+)/

const THREAD_HASH = /^#rv-thread-([A-Za-z0-9_-]+)$/
const REPLY_HASH = /^#rv-reply-([A-Za-z0-9_-]+)$/

export function threadIdFromUrl(url: string | null | undefined): string | null {
  if (!url) return null
  try {
    const match = THREAD_HASH.exec(new URL(url, 'http://agnes.invalid').hash)
    return match?.[1] ?? null
  } catch {
    return null
  }
}

export function replyIdFromUrl(url: string | null | undefined): string | null {
  if (!url) return null
  try {
    const match = REPLY_HASH.exec(new URL(url, 'http://agnes.invalid').hash)
    return match?.[1] ?? null
  } catch {
    return null
  }
}

export function panelFor(item: PanelItem): PanelSpec | null {
  const artifactId = item.target_id
  if (!artifactId) return null
  if (item.kind === 'admin_queue' && item.target_type === REVIEW_QUEUE && item.body) {
    return { name: 'review_queue' }
  }
  if (item.kind === 'admin_queue' && item.target_type === SHARE_REQUEST_QUEUE) {
    return { name: 'share_request', requestId: artifactId }
  }
  if (item.kind === 'agent_shared_with_you') {
    return { name: 'agent_shared', agentId: artifactId }
  }
  if (item.kind === 'agent_share_declined') {
    return { name: 'declines', agentId: artifactId }
  }
  if (item.kind === 'agent_share_decision' || item.kind === 'agent_share_changed') {
    return { name: 'sharing', agentId: artifactId, kind: item.kind }
  }
  if (item.kind === 'artifact_mention') {
    const threadId = threadIdFromUrl(item.url)
    const replyId = threadId ? null : replyIdFromUrl(item.url)
    if (!threadId && !replyId) return null
    return { name: 'mention', artifactId, threadId, replyId, openUrl: item.url ?? null }
  }
  if (item.kind === 'help_record') {
    return { name: 'help_record', recordId: artifactId }
  }
  if (item.kind === 'capability_evidence') {
    return { name: 'capability_evidence', key: artifactId }
  }
  if (item.kind === 'directory_correction_confirm') {
    return { name: 'correction_confirm', correctionId: artifactId }
  }
  if (item.kind === 'capability_proposal') {
    return { name: 'capability_proposal', capabilityId: artifactId }
  }
  if (item.kind === 'artifact_ownership_offer' && item.target_type === OWNERSHIP_TRANSFER_TARGET) {
    return { name: 'ownership_offer', transferId: artifactId }
  }
  if (item.kind === 'memory_owner_digest') {
    return { name: 'owner_digest' }
  }
  if (item.kind === 'memory_question_ask' && item.target_type === QUESTION_ASK_TARGET) {
    return { name: 'question_ask', askId: artifactId }
  }
  if (item.kind === 'artifact_share') {
    return { name: 'share', artifactId, openUrl: item.url ?? null }
  }
  if (item.kind === 'agent_flag') {
    return { name: 'agent_flag', flagId: artifactId }
  }
  if (item.kind === 'data_app_signal') {
    const slug = APP_VIEW_PATH.exec(item.url ?? '')?.[1]
    const signalId = artifactId.slice(artifactId.indexOf(':') + 1)
    if (!slug || !signalId) return null
    return { name: 'app_signal', slug: decodeURIComponent(slug), signalId }
  }
  return null
}

export function agentHref(agentId: string): string {
  return `/agents?open=${encodeURIComponent(agentId)}`
}

export function changeSharingHref(agentId: string): string {
  return `/agents?open=${encodeURIComponent(agentId)}&share=1`
}

export function detailsSrc(artifactId: string): string {
  return `/artifacts/${encodeURIComponent(artifactId)}?embedded=1`
}

export function detailsHref(artifactId: string): string {
  return `/artifacts/${encodeURIComponent(artifactId)}`
}

export interface BodyParts {
  event: string
  details: string[]
}

export function bodyParts(body: string | null | undefined): BodyParts {
  const [event = '', ...details] = (body ?? '')
    .split(' · ')
    .map((part) => part.trim())
    .filter(Boolean)
  return { event, details }
}
