import {
  AtSign,
  BadgeCheck,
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

export interface KindStyle {
  label: string
  Icon: ComponentType<{ className?: string; 'aria-hidden'?: boolean }>
}

const KINDS: Record<string, KindStyle> = {
  admin_queue: { label: 'Admin queue', Icon: LayoutList },
  artifact_access_request: { label: 'Access request', Icon: KeyRound },
  artifact_access_request_declined: { label: 'Access request', Icon: KeyRound },
  agent_schedule_attention: { label: 'Scheduled agent', Icon: Bot },
  artifact_expiry: { label: 'Expiry', Icon: Clock },
  artifact_code_review: { label: 'Live data review', Icon: ShieldAlert },
  artifact_mention: { label: 'Mention', Icon: AtSign },
  artifact_share: { label: 'Shared with you', Icon: Share2 },
  artifact_watch: { label: 'Watch', Icon: Eye },
  store_verification: { label: 'Store', Icon: BadgeCheck },
  store_submission: { label: 'Store', Icon: BadgeCheck },
  corporate_memory_pending: { label: 'Corporate Memory', Icon: BookOpen },
  issue_support_reply: { label: 'Support reply', Icon: LifeBuoy },
  agent_share_decision: { label: 'Agent sharing', Icon: Share2 },
  agent_share_changed: { label: 'Agent sharing', Icon: Share2 },
}

const ADMIN_QUEUES: Record<string, KindStyle> = {
  store_submissions: { label: 'Store submission', Icon: Package },
  store_verification: { label: 'Verification request', Icon: BadgeCheck },
  agent_share_requests: { label: 'Agent share', Icon: Share2 },
  memory_items: { label: 'Corporate Memory', Icon: BookOpen },
  studio_suggestions: { label: 'Studio suggestion', Icon: Lightbulb },
  issue_reports: { label: 'Issue report', Icon: Bug },
}

const WALLET: KindStyle = { label: 'Agent Wallet', Icon: Wallet }
const FALLBACK: KindStyle = { label: 'Notification', Icon: Bell }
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
