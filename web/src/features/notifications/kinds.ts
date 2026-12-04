import type { KindGlyphName } from '../../patterns/KindGlyph'
import { pluralWord } from '../../patterns/pluralize'
import { currentBrand } from '../../brand'

export type KindTone = 'library' | 'plugin' | 'memory' | 'agent' | 'neutral'
export type InboxGlyph = KindGlyphName | 'wallet'

export interface KindStyle {
  label: string
  glyph: InboxGlyph
  tone: KindTone
}

export const TONES: Record<KindTone, { background: string; color: string }> = {
  library: {
    background: 'var(--ds-kind-library-soft)',
    color: 'var(--ds-kind-library-mark, var(--ds-kind-library))',
  },
  plugin: {
    background: 'var(--ds-kind-plugin-soft)',
    color: 'var(--ds-kind-plugin-mark, var(--ds-kind-plugin))',
  },
  memory: {
    background: 'var(--ds-kind-memory-soft)',
    color: 'var(--ds-kind-memory-mark, var(--ds-kind-memory))',
  },
  agent: {
    background: 'var(--ds-kind-agent-soft)',
    color: 'var(--ds-kind-agent-mark, var(--ds-kind-agent))',
  },
  neutral: { background: 'var(--ds-surface-sunken)', color: 'var(--ds-text-secondary)' },
}

const REMEMBERS: KindStyle = {
  get label() {
    return `What ${currentBrand().full} remembers`
  },
  glyph: 'memory',
  tone: 'memory',
}

const KINDS: Record<string, KindStyle> = {
  admin_queue: { label: 'Admin queue', glyph: 'fallback', tone: 'neutral' },
  artifact_access_request: { label: 'Access request', glyph: 'doc', tone: 'library' },
  artifact_access_request_declined: { label: 'Access request', glyph: 'doc', tone: 'library' },
  connection_access_request: { label: 'Connection access', glyph: 'connection', tone: 'neutral' },
  connection_access_decision: { label: 'Connection access', glyph: 'connection', tone: 'neutral' },
  artifact_expiry: { label: 'Expiry', glyph: 'doc', tone: 'library' },
  artifact_code_review: { label: 'Live data review', glyph: 'doc', tone: 'library' },
  artifact_mention: { label: 'Mention', glyph: 'doc', tone: 'library' },
  artifact_ownership_offer: { label: 'Ownership offer', glyph: 'doc', tone: 'library' },
  artifact_ownership_answered: { label: 'Offer answered', glyph: 'doc', tone: 'library' },
  artifact_share: { label: 'Shared with you', glyph: 'doc', tone: 'library' },
  artifact_watch: { label: 'Watch', glyph: 'doc', tone: 'library' },
  store_verification: { label: 'Store', glyph: 'plugins', tone: 'plugin' },
  store_submission: { label: 'Store', glyph: 'plugins', tone: 'plugin' },
  corporate_memory_pending: { label: 'Company memory', glyph: 'memory', tone: 'memory' },
  folder_reindex: { label: 'Folder reindex', glyph: 'library', tone: 'library' },
  sharepoint_crawl_overdue: { label: 'SharePoint crawl', glyph: 'library', tone: 'library' },
  service_account_token_expiry: {
    label: 'Service account token',
    glyph: 'connection',
    tone: 'neutral',
  },
  service_problem: { label: 'Service problem', glyph: 'connection', tone: 'neutral' },
  telemetry_identities_unowned: {
    label: 'Telemetry identities',
    glyph: 'connection',
    tone: 'neutral',
  },
  issue_support_reply: { label: 'Your report', glyph: 'flag', tone: 'neutral' },
  issue_participant: { label: 'Participant', glyph: 'flag', tone: 'neutral' },
  issue_awaiting_reply: { label: 'Waiting for your reply', glyph: 'flag', tone: 'neutral' },
  issue_responder: { label: 'Assigned to your team', glyph: 'flag', tone: 'neutral' },
  issue_responder_reply: { label: 'New reply', glyph: 'flag', tone: 'neutral' },
  issue_connector_paused: { label: 'Issue Connector', glyph: 'flag', tone: 'neutral' },
  data_request_resolved: { label: 'Your data request', glyph: 'flag', tone: 'neutral' },
  agent_share_decision: { label: 'Agent sharing', glyph: 'agent', tone: 'agent' },
  agent_share_declined: { label: 'Agent sharing', glyph: 'agent', tone: 'agent' },
  agent_share_changed: { label: 'Agent sharing', glyph: 'agent', tone: 'agent' },
  agent_shared_with_you: { label: 'Agent sharing', glyph: 'agent', tone: 'agent' },
  agent_transferred: { label: 'Agent ownership', glyph: 'agent', tone: 'agent' },
  template_share_decision: { label: 'Template sharing', glyph: 'agent', tone: 'agent' },
  template_share_declined: { label: 'Template sharing', glyph: 'agent', tone: 'agent' },
  template_shared_with_you: { label: 'Template sharing', glyph: 'agent', tone: 'agent' },
  memory_auto_default: REMEMBERS,
  memory_capture: REMEMBERS,
  memory_curator: { label: 'Memory review', glyph: 'memory', tone: 'memory' },
  memory_curator_role: { label: 'Memory review', glyph: 'memory', tone: 'memory' },
  memory_question_ask: { label: 'Question you may know', glyph: 'memory', tone: 'memory' },
  memory_owner_digest: { label: 'Waiting on you', glyph: 'memory', tone: 'memory' },
  open_question_resolved: { label: 'Your question was answered', glyph: 'memory', tone: 'memory' },
  memory_sensitive_archive: REMEMBERS,
  decision_confirmation_requested: {
    label: 'Decision waiting for your confirmation',
    glyph: 'flag',
    tone: 'neutral',
  },
  decision_rejected: { label: 'Decision not confirmed', glyph: 'flag', tone: 'neutral' },
  decision_retired: { label: 'Decision retired', glyph: 'flag', tone: 'neutral' },
  decision_linked: { label: 'Your decision answers a request', glyph: 'flag', tone: 'neutral' },
  decision_request_routed: {
    label: 'Decision request in your area',
    glyph: 'question',
    tone: 'neutral',
  },
  decision_offer_asked: { label: 'Asked to settle', glyph: 'question', tone: 'neutral' },
  decision_offer_answered: {
    label: 'Your colleague answered',
    glyph: 'question',
    tone: 'neutral',
  },
  decision_offer_disagreed: { label: 'People disagree', glyph: 'question', tone: 'neutral' },
  decision_offer_fact_check: { label: 'Check a fact', glyph: 'question', tone: 'neutral' },
  decision_request_draft: {
    label: 'Your agent drafted a request',
    glyph: 'question',
    tone: 'neutral',
  },
  decision_request_resolved: {
    label: 'Decision request answered',
    glyph: 'question',
    tone: 'neutral',
  },
  metric_owner: { label: 'Metric needs your attention', glyph: 'metric', tone: 'neutral' },
  certified_query_recertified: {
    label: 'Certified query certified again',
    glyph: 'metric',
    tone: 'neutral',
  },
  certification_request_resolved: {
    label: 'Your certification request',
    glyph: 'metric',
    tone: 'neutral',
  },
  semantic_sync_prune_skipped: { label: 'Semantic layer sync', glyph: 'metric', tone: 'neutral' },
  knowledge_report: { label: 'Reported in Brain', glyph: 'flag', tone: 'neutral' },
  monitoring_finding: { label: 'Number needs attention', glyph: 'metrics', tone: 'neutral' },
  agent_flag: { label: 'Agent flag', glyph: 'flag', tone: 'agent' },
  knowledge_report_resolved: { label: 'Your report was resolved', glyph: 'flag', tone: 'neutral' },
  help_record: { label: 'Did it help?', glyph: 'agent', tone: 'agent' },
  directory_correction_decided: { label: 'Directory correction', glyph: 'flag', tone: 'neutral' },
  capability_evidence: { label: 'Did it help?', glyph: 'agent', tone: 'agent' },
  directory_correction_confirm: { label: 'Confirm a correction', glyph: 'flag', tone: 'neutral' },
  capability_proposal: { label: 'Capability', glyph: 'agent', tone: 'neutral' },
  chat_approval: { label: 'Approval in a conversation', glyph: 'chat', tone: 'agent' },
  chat_question: { label: 'Question in a conversation', glyph: 'chat', tone: 'agent' },
}

const ADMIN_QUEUES: Record<string, KindStyle> = {
  store_submissions: { label: 'Store submission', glyph: 'plugins', tone: 'plugin' },
  store_verification: { label: 'Verification request', glyph: 'plugins', tone: 'plugin' },
  agent_share_requests: { label: 'Agent share', glyph: 'agent', tone: 'agent' },
  memory_items: { label: 'Company memory', glyph: 'memory', tone: 'memory' },
  studio_suggestions: { label: 'Studio suggestion', glyph: 'bulb', tone: 'neutral' },
  issue_reports: { label: 'Issue report', glyph: 'flag', tone: 'neutral' },
  semantic_findings: { label: 'Semantic finding', glyph: 'metric', tone: 'neutral' },
  semantic_reports: { label: 'Wrong-answer report', glyph: 'flag', tone: 'neutral' },
  certification_requests: { label: 'Certification request', glyph: 'metric', tone: 'neutral' },
  data_requests: { label: 'Data request', glyph: 'flag', tone: 'neutral' },
  directory_corrections: { label: 'Directory correction', glyph: 'flag', tone: 'neutral' },
  orphaned_agents: { label: 'Agent without an active owner', glyph: 'agent', tone: 'agent' },
  source_gaps: { label: 'Source gaps', glyph: 'memory', tone: 'memory' },
  open_questions: { label: 'Open questions', glyph: 'memory', tone: 'memory' },
  memory_review: { label: 'Memory review', glyph: 'memory', tone: 'memory' },
  membership_change_tracking: {
    label: 'Membership Change Tracking',
    glyph: 'library',
    tone: 'library',
  },
}

const ROLLED_UP_QUEUES = new Set([
  'source_gaps',
  'open_questions',
  'memory_review',
  'membership_change_tracking',
])

export const QUEUE_GROUP_LABELS: Record<string, string> = {
  store_submissions: 'Store submissions',
  store_verification: 'Verification requests',
  agent_share_requests: 'Agent share requests',
  memory_items: 'Company memory',
  studio_suggestions: 'Studio suggestions',
  issue_reports: 'Issue reports',
  semantic_findings: 'Semantic findings',
  semantic_reports: 'Wrong-answer reports',
  certification_requests: 'Certification requests',
  data_requests: 'Data requests',
  directory_corrections: 'Directory corrections',
  orphaned_agents: 'Agents without an active owner',
  source_gaps: 'Source gaps',
  open_questions: 'Open questions',
  memory_review: 'Memory review',
  membership_change_tracking: 'Membership Change Tracking',
}

const QUEUE_NOUNS: Record<string, [string, string]> = {
  store_submissions: ['store submission', 'store submissions'],
  store_verification: ['verification request', 'verification requests'],
  agent_share_requests: ['agent share request', 'agent share requests'],
  memory_items: ['Company memory item', 'Company memory items'],
  studio_suggestions: ['Studio suggestion', 'Studio suggestions'],
  issue_reports: ['issue report', 'issue reports'],
  semantic_findings: ['semantic finding', 'semantic findings'],
  semantic_reports: ['wrong-answer report', 'wrong-answer reports'],
  certification_requests: ['certification request', 'certification requests'],
  data_requests: ['data request', 'data requests'],
  directory_corrections: ['directory correction', 'directory corrections'],
  orphaned_agents: ['agent without an active owner', 'agents without an active owner'],
}

export function olderLabel(queue: string, count: number | null): string {
  const [one, many] = QUEUE_NOUNS[queue] ?? ['item', 'items']
  if (count === null) return `Older ${many}`
  return `${count} older ${pluralWord(count, one, many)}`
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

export function isRolledUp(item: { kind: string; target_type?: string | null }): boolean {
  return item.kind === 'admin_queue' && ROLLED_UP_QUEUES.has(item.target_type ?? '')
}

export function rolledUpCount(item: { title: string; body?: string | null }): number | null {
  const match = /\d+/.exec(item.title) ?? /^\d+/.exec(item.body ?? '')
  return match ? Number(match[0]) : null
}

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

const WALLET: KindStyle = { label: 'Agent Wallet', glyph: 'wallet', tone: 'neutral' }
const FALLBACK: KindStyle = { label: 'Notification', glyph: 'fallback', tone: 'neutral' }
const WALLET_PREFIXES = ['access.', 'purchase.', 'wallet.', 'allowance.', 'merchant.']

export function kindStyle(kind: string, targetType?: string | null): KindStyle {
  const queue =
    kind === 'admin_queue' && targetType && Object.hasOwn(ADMIN_QUEUES, targetType)
      ? ADMIN_QUEUES[targetType]
      : undefined
  if (queue) return queue
  const known = Object.hasOwn(KINDS, kind) ? KINDS[kind] : undefined
  if (known) return known
  if (WALLET_PREFIXES.some((prefix) => kind.startsWith(prefix))) return WALLET
  return FALLBACK
}

const QUEUE_AREAS: [string, string][] = [
  ['/admin/store/lint', 'Store lint'],
  ['/admin/improvement/source-gaps', 'Source gaps'],
  ['/admin/improvement/data-requests', 'Data requests'],
  ['/admin/improvement/questions', 'Open knowledge questions'],
  ['/admin/improvement', 'Improvement'],
  ['/admin/semantic-layer', 'Semantic layer'],
  ['/metric-catalog/requests', 'Certification requests'],
  ['/admin/store', 'Store'],
  ['/admin/corporate-memory', 'Company memory'],
  ['/admin/studio', 'Studio'],
  ['/admin/issues', 'Issue reports'],
  ['/admin/agents/requests', 'Agent sharing'],
  ['/admin/agents', 'Agents'],
  ['/admin/access', 'Access'],
  ['/admin/data-sources', 'Data'],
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

export function namedQueueTitle(item: {
  kind: string
  target_type?: string | null
  title?: string
  body?: string | null
}): string | null {
  return isRolledUp(item) && item.body && item.title ? item.title : null
}

export function kindLabel(item: {
  kind: string
  target_type?: string | null
  title?: string
  body?: string | null
}): string {
  return namedQueueTitle(item) ?? kindStyle(item.kind, item.target_type).label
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
