import {
  AtSign,
  Bell,
  BookOpen,
  Bot,
  Bug,
  Clock,
  Eye,
  KeyRound,
  LayoutList,
  LifeBuoy,
  Lightbulb,
  Package,
  Share2,
  ShieldAlert,
  Wallet,
} from '@keboola/design/icons'
import type { ComponentType } from 'react'

export type KindTone = 'danger' | 'plugin' | 'warn' | 'memory' | 'agent' | 'info' | 'neutral'

export interface KindStyle {
  label: string
  Icon: ComponentType<{
    className?: string
    size?: number
    strokeWidth?: number
    'aria-hidden'?: boolean
  }>
  tone: KindTone
}

export const TONES: Record<KindTone, { background: string; color: string }> = {
  danger: { background: 'var(--ds-accent-danger-bg)', color: 'var(--ds-accent-danger-ink)' },
  plugin: { background: 'var(--ds-resource-plugin-soft)', color: 'var(--ds-resource-plugin-ink)' },
  warn: { background: 'var(--ds-accent-warn-bg)', color: 'var(--ds-accent-warn-ink)' },
  memory: { background: 'var(--ds-resource-memory-soft)', color: 'var(--ds-resource-memory-ink)' },
  agent: { background: 'var(--ds-resource-agent-soft)', color: 'var(--ds-resource-agent-ink)' },
  info: { background: 'var(--ds-accent-info-bg)', color: 'var(--ds-accent-info-ink)' },
  neutral: { background: 'var(--ds-surface-sunken)', color: 'var(--ds-text-secondary)' },
}

const KINDS: Record<string, KindStyle> = {
  admin_queue: { label: 'Admin queue', Icon: LayoutList, tone: 'neutral' },
  artifact_access_request: { label: 'Access request', Icon: KeyRound, tone: 'info' },
  artifact_access_request_declined: { label: 'Access request', Icon: KeyRound, tone: 'info' },
  agent_schedule_attention: { label: 'Scheduled agent', Icon: Bot, tone: 'agent' },
  artifact_expiry: { label: 'Expiry', Icon: Clock, tone: 'warn' },
  artifact_code_review: { label: 'Live data review', Icon: ShieldAlert, tone: 'warn' },
  artifact_mention: { label: 'Mention', Icon: AtSign, tone: 'info' },
  artifact_share: { label: 'Shared with you', Icon: Share2, tone: 'info' },
  artifact_watch: { label: 'Watch', Icon: Eye, tone: 'neutral' },
  store_verification: { label: 'Store', Icon: Package, tone: 'plugin' },
  store_submission: { label: 'Store', Icon: Package, tone: 'plugin' },
  corporate_memory_pending: { label: 'Corporate Memory', Icon: BookOpen, tone: 'memory' },
  issue_support_reply: { label: 'Support reply', Icon: LifeBuoy, tone: 'neutral' },
  agent_share_decision: { label: 'Agent sharing', Icon: Share2, tone: 'agent' },
  agent_share_changed: { label: 'Agent sharing', Icon: Share2, tone: 'agent' },
}

const ADMIN_QUEUES: Record<string, KindStyle> = {
  store_submissions: { label: 'Store submission', Icon: Package, tone: 'plugin' },
  store_verification: { label: 'Verification request', Icon: Package, tone: 'plugin' },
  agent_share_requests: { label: 'Agent share', Icon: Share2, tone: 'agent' },
  memory_items: { label: 'Corporate Memory', Icon: BookOpen, tone: 'memory' },
  studio_suggestions: { label: 'Studio suggestion', Icon: Lightbulb, tone: 'warn' },
  issue_reports: { label: 'Issue report', Icon: Bug, tone: 'danger' },
}

export const QUEUE_GROUP_LABELS: Record<string, string> = {
  store_submissions: 'Store submissions',
  store_verification: 'Verification requests',
  agent_share_requests: 'Agent share requests',
  memory_items: 'Corporate Memory',
  studio_suggestions: 'Studio suggestions',
  issue_reports: 'Issue reports',
}

const QUEUE_NOUNS: Record<string, [string, string]> = {
  store_submissions: ['store submission', 'store submissions'],
  store_verification: ['verification request', 'verification requests'],
  agent_share_requests: ['agent share request', 'agent share requests'],
  memory_items: ['Corporate Memory item', 'Corporate Memory items'],
  studio_suggestions: ['Studio suggestion', 'Studio suggestions'],
  issue_reports: ['issue report', 'issue reports'],
}

export function olderLabel(queue: string, count: number | null): string {
  const [one, many] = QUEUE_NOUNS[queue] ?? ['item', 'items']
  if (count === null) return `Older ${many}`
  return `${count} older ${count === 1 ? one : many}`
}

export function isQueueKey(key: string): boolean {
  return key in QUEUE_GROUP_LABELS
}

const QUEUE_URLS: [string, string][] = [
  ['/admin/store/submissions', 'store_submissions'],
  ['/admin/agents/requests', 'agent_share_requests'],
  ['/admin/corporate-memory', 'memory_items'],
  ['/admin/studio', 'studio_suggestions'],
  ['/admin/issues', 'issue_reports'],
]

export function isBacklog(item: { kind: string; target_type?: string | null }): boolean {
  return item.kind === 'admin_queue' && item.target_type === 'admin_queue'
}

export function isQueueItem(item: { kind: string; target_type?: string | null }): boolean {
  return (
    item.kind === 'admin_queue' &&
    !isBacklog(item) &&
    (item.target_type ?? '') in QUEUE_GROUP_LABELS
  )
}

export function backlogQueue(item: {
  target_id?: string | null
  url?: string | null
}): string | null {
  if (item.target_id && item.target_id in QUEUE_GROUP_LABELS) return item.target_id
  if (!item.url) return null
  let path: string
  try {
    path = new URL(item.url, 'http://agnes.invalid').pathname
  } catch {
    return null
  }
  const hit = QUEUE_URLS.find(([prefix]) => path === prefix || path.startsWith(prefix + '/'))
  return hit ? hit[1] : null
}

const WALLET: KindStyle = { label: 'Agent Wallet', Icon: Wallet, tone: 'neutral' }
const FALLBACK: KindStyle = { label: 'Notification', Icon: Bell, tone: 'neutral' }
const WALLET_PREFIXES = ['access.', 'purchase.', 'wallet.', 'allowance.', 'merchant.']

export function kindStyle(kind: string, targetType?: string | null): KindStyle {
  const queue = kind === 'admin_queue' && targetType ? ADMIN_QUEUES[targetType] : undefined
  if (queue) return queue
  const known = KINDS[kind]
  if (known) return known
  if (WALLET_PREFIXES.some((prefix) => kind.startsWith(prefix))) return WALLET
  return FALLBACK
}

const QUEUE_AREAS: [string, string][] = [
  ['/admin/store/lint', 'Store lint'],
  ['/admin/store', 'Store'],
  ['/admin/corporate-memory', 'Corporate Memory'],
  ['/admin/studio', 'Studio'],
  ['/admin/issues', 'Issue reports'],
  ['/admin/agents/requests', 'Agent sharing'],
  ['/admin/agents', 'Agents'],
  ['/admin/access', 'Access'],
]

export function queueArea(url: string | null | undefined): string {
  if (!url) return 'Admin queue'
  let path: string
  try {
    path = new URL(url, 'http://agnes.invalid').pathname
  } catch {
    return 'Admin queue'
  }
  const hit = QUEUE_AREAS.find(([prefix]) => path === prefix || path.startsWith(prefix + '/'))
  return hit ? hit[1] : 'Admin queue'
}

export function kindLabel(item: { kind: string; target_type?: string | null }): string {
  return kindStyle(item.kind, item.target_type).label
}

export function backlogCount(item: { title: string }): number | null {
  const match = /^\d+/.exec(item.title)
  return match ? Number(match[0]) : null
}

export function displayTitle(item: {
  kind: string
  title: string
  target_type?: string | null
  target_id?: string | null
  url?: string | null
}): string {
  if (!isBacklog(item)) return item.title
  const queue = backlogQueue(item)
  return queue ? olderLabel(queue, backlogCount(item)) : item.title
}
