import {
  AtSign,
  BadgeCheck,
  Bell,
  BookOpen,
  Bot,
  Clock,
  Eye,
  FolderSync,
  KeyRound,
  LayoutList,
  LifeBuoy,
  Share2,
  ShieldAlert,
  Wallet,
} from '@keboola/design/icons'
import type { ComponentType } from 'react'

export interface KindStyle {
  label: string
  Icon: ComponentType<{ className?: string; 'aria-hidden'?: boolean }>
  verb: string
}

const KINDS: Record<string, KindStyle> = {
  admin_queue: { label: 'Admin queue', Icon: LayoutList, verb: 'Review' },
  artifact_access_request: { label: 'Access request', Icon: KeyRound, verb: 'Review request' },
  artifact_access_request_declined: { label: 'Access request', Icon: KeyRound, verb: 'View' },
  agent_schedule_attention: { label: 'Scheduled agent', Icon: Bot, verb: 'See run' },
  artifact_expiry: { label: 'Expiry', Icon: Clock, verb: 'Extend' },
  artifact_code_review: { label: 'Live data review', Icon: ShieldAlert, verb: 'Review data' },
  artifact_mention: { label: 'Mention', Icon: AtSign, verb: 'View' },
  artifact_share: { label: 'Shared with you', Icon: Share2, verb: 'View' },
  artifact_watch: { label: 'Watch', Icon: Eye, verb: 'View' },
  store_verification: { label: 'Store', Icon: BadgeCheck, verb: 'View' },
  store_submission: { label: 'Store', Icon: BadgeCheck, verb: 'View' },
  corporate_memory_pending: { label: 'Corporate Memory', Icon: BookOpen, verb: 'View' },
  folder_reindex: { label: 'Folder reindex', Icon: FolderSync, verb: 'View' },
  issue_support_reply: { label: 'Support reply', Icon: LifeBuoy, verb: 'View' },
  agent_share_decision: { label: 'Agent sharing', Icon: Share2, verb: 'View agent' },
  agent_share_changed: { label: 'Agent sharing', Icon: Share2, verb: 'View agent' },
  agent_shared_with_you: { label: 'Agent sharing', Icon: Share2, verb: 'View agent' },
}

const ADMIN_QUEUE_LABELS: Record<string, string> = {
  store_submissions: 'Store submission',
  store_verification: 'Verification request',
  agent_share_requests: 'Agent share',
  memory_items: 'Corporate Memory',
  studio_suggestions: 'Studio suggestion',
  issue_reports: 'Issue report',
}

const WALLET: KindStyle = { label: 'Agent Wallet', Icon: Wallet, verb: 'View' }
const FALLBACK: KindStyle = { label: 'Notification', Icon: Bell, verb: 'View' }
const WALLET_PREFIXES = ['access.', 'purchase.', 'wallet.', 'allowance.', 'merchant.']

export function kindStyle(kind: string, targetType?: string | null): KindStyle {
  const known = KINDS[kind]
  const queueLabel =
    kind === 'admin_queue' && targetType && Object.hasOwn(ADMIN_QUEUE_LABELS, targetType)
      ? ADMIN_QUEUE_LABELS[targetType]
      : undefined
  if (known && queueLabel) return { ...known, label: queueLabel }
  if (known) return known
  if (WALLET_PREFIXES.some((prefix) => kind.startsWith(prefix))) return WALLET
  return FALLBACK
}

export function kindLabel(item: { kind: string; target_type?: string | null }): string {
  return kindStyle(item.kind, item.target_type).label
}

export function actionLabel(kind: string, needsYou: boolean): string {
  return needsYou ? kindStyle(kind).verb : 'View'
}
