import {
  AtSign,
  BadgeCheck,
  Bell,
  BookOpen,
  Bot,
  Clock,
  Eye,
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
  issue_support_reply: { label: 'Support reply', Icon: LifeBuoy, verb: 'View' },
}

const WALLET: KindStyle = { label: 'Agent Wallet', Icon: Wallet, verb: 'View' }
const FALLBACK: KindStyle = { label: 'Notification', Icon: Bell, verb: 'View' }
const WALLET_PREFIXES = ['access.', 'purchase.', 'wallet.', 'allowance.', 'merchant.']

export function kindStyle(kind: string): KindStyle {
  if (KINDS[kind]) return KINDS[kind]
  if (WALLET_PREFIXES.some((prefix) => kind.startsWith(prefix))) return WALLET
  return FALLBACK
}

export function actionLabel(kind: string, needsYou: boolean): string {
  return needsYou ? kindStyle(kind).verb : 'View'
}

const QUEUE_AREAS: [string, string][] = [
  ['/admin/store/lint', 'Store lint'],
  ['/admin/store', 'Store'],
  ['/admin/corporate-memory', 'Corporate Memory'],
  ['/admin/studio', 'Studio'],
  ['/admin/issues', 'Issue reports'],
  ['/admin/agents', 'Agents'],
  ['/admin/access', 'Access'],
  ['/admin/requests', 'Requests'],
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
