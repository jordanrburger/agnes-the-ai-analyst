import type { components } from '../../api/schema'
import { ApiError } from '../../api/errors'
import { pluralize } from '../../patterns/pluralize'
import { formatNumber, formatUsd } from '../../patterns/numberFormat'
import { currentBrand } from '../../brand'

export type Trigger = components['schemas']['TriggerOut']
export type TriggerWithSecret = components['schemas']['TriggerWithSecretOut']
export type Delivery = components['schemas']['TriggerDeliveryOut']
export type CreateTrigger = components['schemas']['CreateTriggerRequest']
export type Approvals = components['schemas']['ToolApprovalsResponse']
export type ApprovalItem = components['schemas']['ToolApprovalAvailable']
export type Credential = components['schemas']['CredentialBindingOut']
export type Execution = components['schemas']['ExecutionProfileResponse']
export type ExecutionBody = components['schemas']['ExecutionProfileBody']
export type Run = components['schemas']['AgentRunOut']
export type RunPage = components['schemas']['AgentRunListOut']
export type RunDetail = components['schemas']['AgentRunDetailOut']
export type CancelResult = components['schemas']['AgentRunCancelOut']
export type PassthroughTool = components['schemas']['PassthroughToolDTO']
export type DailyLimit = components['schemas']['DailySpendLimit']

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const text = (value: unknown): string => (typeof value === 'string' ? value : '')

export function errorCode(failure: unknown): string {
  if (!(failure instanceof ApiError)) return ''
  const detail = failure.detail
  if (isRecord(detail)) return text(detail.code) || text(detail.kind) || text(detail.error)
  return ''
}

function serverMessage(failure: unknown): string {
  if (!(failure instanceof ApiError)) return ''
  const detail = failure.detail
  if (isRecord(detail)) return text(detail.message) || text(detail.hint)
  return text(detail)
}

export type LoadFailure = 'pg' | 'disabled' | 'chat' | 'error'

export function loadFailure(failure: unknown): LoadFailure {
  if (!(failure instanceof ApiError)) return 'error'
  const code = errorCode(failure)
  if (failure.status === 501 || code === 'requires_postgres_backend') return 'pg'
  if (code === 'agent_profiles_disabled') return 'disabled'
  if (code === 'chat_access_denied') return 'chat'
  return 'error'
}

export const MESSAGES: Record<string, string> = {
  mcp_source_not_found: 'That MCP source no longer exists — reload the page.',
  oauth_source_not_supported:
    'This MCP source signs in per user with OAuth; an agent credential cannot stand in for it.',
  source_auth_method_not_supported:
    'This MCP source does not authenticate with a bearer or basic credential, so there is nothing to store.',
  source_not_in_agent_scope:
    'This agent does not use that connection yet — add it under Capabilities first.',
  unknown_git_host: 'That git host is not supported.',
  value_required: 'Paste the credential value.',
  value_too_long: 'That value is too long for a credential (16 KiB at most).',
  vault_key_not_configured:
    'The server has no vault key (AGNES_VAULT_KEY), so it cannot store secrets — ask an admin.',
  vault_key_invalid: 'The server’s vault key (AGNES_VAULT_KEY) is not valid — ask an admin.',
  credential_not_found: 'That credential was already removed.',
  invalid_name:
    'Name must be a single label — letters, digits, dashes or underscores, max 64 characters.',
  invalid_verifier: 'Pick a verifier: agnes, github or linear.',
  invalid_prompt_template: 'The prompt template does not parse',
  invalid_event_filter: 'An event filter entry is not valid',
  invalid_payload_filter: 'A payload condition is not valid',
  invalid_rate_limit: 'Rate limit must be a whole number from 1 to 10000 per hour.',
  get secret_not_allowed() {
    return `A secret can be supplied only for the github and linear verifiers — ${currentBrand().full} generates the agnes one.`
  },
  invalid_secret: 'A supplied secret must be 16–512 characters.',
  trigger_limit: 'This agent already has the maximum of 20 triggers — delete one first.',
  trigger_name_taken: 'This agent already has a trigger with that name — pick another.',
  trigger_not_found: 'That trigger no longer exists — reload the page.',
  agent_not_found: 'This agent no longer exists on the server — reload the page.',
  tools_runtime_unavailable:
    'Tools only is off on this instance, so this agent keeps running in a sandbox.',
  run_review_unavailable:
    'Answer review is off on this instance, so this agent delivers its answers unreviewed.',
  not_available_to_agent_session: 'This can only be changed from an interactive login.',
}

const WITH_DETAIL = new Set([
  'invalid_prompt_template',
  'invalid_event_filter',
  'invalid_payload_filter',
])

export function mutationError(failure: unknown, fallback: string): string {
  if (!(failure instanceof ApiError)) return fallback
  const code = errorCode(failure)
  if (failure.status === 501 || code === 'requires_postgres_backend')
    return 'This needs the Postgres app-state backend, which this instance does not run.'
  const mapped = MESSAGES[code]
  const message = serverMessage(failure)
  if (mapped && message && WITH_DETAIL.has(code)) return `${mapped}: ${message}`
  if (mapped) return mapped
  return message || fallback
}

export function formatDuration(ms: number | null | undefined): string {
  if (ms == null) return ''
  const s = Math.round(ms / 1000)
  if (s < 60) return `${s}s`
  const m = Math.floor(s / 60)
  if (m < 60) return `${m}m ${s % 60}s`
  return `${Math.floor(m / 60)}h ${m % 60}m`
}

export function formatCost(value: number | string | null | undefined): string {
  if (value == null) return ''
  const n = Number(value)
  if (!Number.isFinite(n)) return ''
  return formatUsd(n, n < 0.01 && n > 0 ? 4 : 2)
}

export function addChips(list: readonly string[], draft: string): string[] {
  const out = [...list]
  for (const raw of draft.split(/[\s,]+/)) {
    const value = raw.trim()
    if (value && !out.includes(value)) out.push(value)
  }
  return out
}

export function sentence(word: string): string {
  const clean = word.replace(/_/g, ' ').trim()
  return clean.charAt(0).toUpperCase() + clean.slice(1)
}

export function conditionText(condition: Record<string, unknown>): string {
  const path = text(condition.path)
  const op = text(condition.op)
  if (!('value' in condition)) return `${path} ${op}`
  const value = condition.value
  if (typeof value === 'string') {
    try {
      JSON.parse(value)
      return `${path} ${op} ${JSON.stringify(value)}`
    } catch {
      return `${path} ${op} ${value}`
    }
  }
  return `${path} ${op} ${JSON.stringify(value)}`
}

export const whenLines = (value: string): string[] =>
  value
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)

export type Verifier = 'agnes' | 'github' | 'linear'

export interface TriggerForm {
  name: string
  verifier: Verifier
  secret: string
  prompt: string
  events: string[]
  eventsDraft: string
  when: string
  rate: string
  enabled: boolean
}

export const blankTriggerForm = (): TriggerForm => ({
  name: '',
  verifier: 'agnes',
  secret: '',
  prompt: '',
  events: [],
  eventsDraft: '',
  when: '',
  rate: '60',
  enabled: true,
})

export const suppliesSecret = (verifier: Verifier): boolean =>
  verifier === 'github' || verifier === 'linear'

export function triggerRequest(
  form: TriggerForm,
): { body: CreateTrigger; error?: never } | { error: string; body?: never } {
  const name = form.name.trim()
  if (!name || !form.prompt.trim()) return { error: 'Name and prompt template are required.' }
  const rawRate = form.rate.trim()
  const rate = Number.parseInt(rawRate, 10)
  if (rawRate && (!Number.isFinite(rate) || String(rate) !== rawRate))
    return { error: MESSAGES.invalid_rate_limit ?? '' }
  const conditions = whenLines(form.when)
  const body: CreateTrigger = {
    name,
    verifier: form.verifier,
    prompt_template: form.prompt,
    event_filter: addChips(form.events, form.eventsDraft),
    enabled: form.enabled,
    ...(conditions.length ? { payload_filter: conditions } : {}),
    ...(rawRate ? { rate_limit_per_hour: rate } : {}),
    ...(suppliesSecret(form.verifier) && form.secret.trim() ? { secret: form.secret.trim() } : {}),
  }
  return { body }
}

export const sameSet = (a: readonly string[], b: readonly string[]): boolean =>
  JSON.stringify([...a].sort()) === JSON.stringify([...b].sort())

const AREAS: { name: string; test: (name: string) => boolean }[] = [
  { name: 'Agents', test: (n) => n.startsWith('agent_') },
  { name: 'Semantic layer & metrics', test: (n) => /semantic|glossary|metric/i.test(n) },
  { name: 'Issues', test: (n) => n.startsWith('issue_') || n === 'report_issue' },
  {
    name: 'Library, store & skills',
    test: (n) =>
      n.startsWith('store_') ||
      n.startsWith('library_') ||
      n.startsWith('marketplace_') ||
      [
        'skills',
        'skill_read',
        'chat_skills',
        'contribute_skill',
        'delete_contributed_skill',
        'list_contributed_skills',
      ].includes(n),
  },
  { name: 'Stack', test: (n) => n.startsWith('stack_') },
  { name: 'Data apps', test: (n) => n.startsWith('data_app_') || n.startsWith('agnes_data_app_') },
]

export const AREA_ORDER = [...AREAS.map((area) => area.name), 'Other']

export const areaOf = (name: string): string =>
  AREAS.find((area) => area.test(name))?.name ?? 'Other'

export interface ApprovalGroup {
  name: string
  kind: string
  sourceId: string | null
  items: ApprovalItem[]
}

export function approvalGroups(
  available: readonly ApprovalItem[],
  toolSource: Readonly<Record<string, string>>,
): ApprovalGroup[] {
  const groups: ApprovalGroup[] = []
  const byName = new Map<string, ApprovalGroup>()
  for (const item of available) {
    let group = byName.get(item.source)
    if (!group) {
      group = { name: item.source, kind: item.kind, sourceId: null, items: [] }
      byName.set(item.source, group)
      groups.push(group)
    }
    if (item.kind === 'passthrough' && !group.sourceId)
      group.sourceId = toolSource[item.key.slice('tool:'.length)] ?? null
    group.items.push(item)
  }
  return groups
}

export function knownKeys(
  available: readonly ApprovalItem[],
  groups: readonly ApprovalGroup[],
): Set<string> {
  const known = new Set(available.map((item) => item.key))
  for (const group of groups) if (group.sourceId) known.add(`source:${group.sourceId}`)
  return known
}

export interface ApprovedEntry {
  key: string
  label: string
  source: string
  mutating: boolean
}

export function approvedEntries(
  working: readonly string[],
  groups: readonly ApprovalGroup[],
): ApprovedEntry[] {
  const resolved = new Map<string, Omit<ApprovedEntry, 'key'>>()
  for (const group of groups) {
    for (const item of group.items)
      resolved.set(item.key, {
        label: item.label,
        source: group.kind === 'agnes' ? '' : group.name,
        mutating: item.mutating,
      })
    if (group.sourceId)
      resolved.set(`source:${group.sourceId}`, {
        label: `All tools of ${group.name}`,
        source: '',
        mutating: false,
      })
  }
  return working.flatMap((key) => {
    const entry = resolved.get(key)
    return entry ? [{ key, ...entry }] : []
  })
}

export function focusedTool(
  want: string,
  available: readonly ApprovalItem[],
): ApprovalItem | undefined {
  const name = want.toLowerCase()
  const tail = name.split('__').pop() ?? name
  return available.find((item) => {
    const label = item.label.toLowerCase()
    const key = item.key.toLowerCase()
    return (
      label === name ||
      label === tail ||
      key === name ||
      key.slice(key.lastIndexOf(':') + 1) === tail
    )
  })
}

export type Runtime = 'sandbox' | 'tools'

export type RunReview = 'off' | 'background' | 'always'

const RUN_REVIEWS: readonly RunReview[] = ['off', 'background', 'always']

export const runReviewOf = (value: unknown): RunReview =>
  RUN_REVIEWS.find((option) => option === value) ?? 'off'

export interface ExecForm {
  runtime: Runtime
  runReview: RunReview
  template: string
  hosts: string[]
  hostsDraft: string
  maxTurns: string
  toolTimeout: string
  budget: string
  runMinutes: string
}

const numberText = (value: number | null | undefined): string =>
  value == null ? '' : String(value)

export function execFormFrom(
  profile: Execution['profile'] | null,
  runtime: Runtime,
  runReview: RunReview = 'off',
): ExecForm {
  return {
    runtime,
    runReview,
    template: profile?.sandbox_template ?? '',
    hosts: [...(profile?.egress_allow ?? [])],
    hostsDraft: '',
    maxTurns: numberText(profile?.max_turns),
    toolTimeout: numberText(profile?.tool_timeout_s),
    budget: numberText(profile?.run_budget_usd),
    runMinutes: numberText(profile?.max_run_minutes),
  }
}

export const execIsBlank = (form: ExecForm): boolean =>
  !form.template &&
  !form.hosts.length &&
  !form.hostsDraft.trim() &&
  !form.maxTurns.trim() &&
  !form.toolTimeout.trim() &&
  !form.budget.trim() &&
  !form.runMinutes.trim()

export function execPending(form: ExecForm, saved: ExecForm): boolean {
  if (form.hostsDraft.trim()) return true
  if (form.runtime !== saved.runtime) return true
  if (form.runReview !== saved.runReview) return true
  return (
    form.template !== saved.template ||
    form.maxTurns.trim() !== saved.maxTurns ||
    form.toolTimeout.trim() !== saved.toolTimeout ||
    form.budget.trim() !== saved.budget ||
    form.runMinutes.trim() !== saved.runMinutes ||
    JSON.stringify(form.hosts) !== JSON.stringify(saved.hosts)
  )
}

function optionalNumber(
  raw: string,
  integer: boolean,
  label: string,
): { value: number | null; error?: never } | { error: string; value?: never } {
  const value = raw.trim()
  if (!value) return { value: null }
  const n = Number(value)
  if (!Number.isFinite(n) || n <= 0 || (integer && Math.floor(n) !== n))
    return {
      error: `${label} must be a positive ${integer ? 'whole number' : 'number'}, or empty for the default.`,
    }
  return { value: n }
}

export function execRequest(
  form: ExecForm,
): { body: ExecutionBody; error?: never } | { error: string; body?: never } {
  const hosts = addChips(form.hosts, form.hostsDraft)
  if (execIsBlank({ ...form, hosts, hostsDraft: '' })) return { body: {} }
  const turns = optionalNumber(form.maxTurns, true, 'Max turns')
  const timeout = optionalNumber(form.toolTimeout, true, 'Tool timeout')
  const budget = optionalNumber(form.budget, false, 'Run budget')
  const minutes = optionalNumber(form.runMinutes, true, 'Run duration')
  const error = turns.error ?? timeout.error ?? budget.error ?? minutes.error
  if (error) return { error }
  return {
    body: {
      sandbox_template: form.template || null,
      egress_allow: hosts,
      max_turns: turns.value ?? null,
      tool_timeout_s: timeout.value ?? null,
      run_budget_usd: budget.value ?? null,
      max_run_minutes: minutes.value ?? null,
    },
  }
}

export function runsSummary(rows: readonly Run[] | undefined, hasMore: boolean): string {
  if (!rows) return '…'
  if (!rows.length) return 'None yet'
  const asking = rows.filter((row) => row.asks_owner).length
  if (asking) return `${pluralize(asking, 'needs', 'need')} you`
  return `${rows.length}${hasMore ? '+' : ''} recent`
}

export interface AgentFacts {
  model: string
  tokenBudgetMonthly: number | null
  runtime: Runtime
  runReview: RunReview
  ownerUserId: string
  scoped: boolean
  policiedTables: { name: string; rowsVisible: number | null }[]
  collections: { name: string; all: boolean }[]
}

export function parseAgentFacts(raw: unknown): AgentFacts {
  const row = isRecord(raw) ? raw : {}
  const list = (value: unknown) => (Array.isArray(value) ? value.filter(isRecord) : [])
  const budget = row.token_budget_monthly == null ? null : Number(row.token_budget_monthly)
  return {
    model: text(row.model),
    tokenBudgetMonthly: budget != null && Number.isFinite(budget) && budget >= 0 ? budget : null,
    runtime: row.runtime === 'tools' ? 'tools' : 'sandbox',
    runReview: runReviewOf(row.run_review),
    ownerUserId: text(row.owner_user_id),
    scoped: ['plugins_mode', 'connections_mode', 'tables_mode', 'memory_mode'].every(
      (field) => row[field] === 'selected',
    ),
    policiedTables: list(row.policied_tables).map((table) => {
      const policy = isRecord(table.policy) ? table.policy : {}
      const rows = policy.rows_visible
      return {
        name: text(table.name) || text(table.table_id),
        rowsVisible: typeof rows === 'number' ? rows : null,
      }
    }),
    collections: list(row.sharepoint_collections_in_scope).map((collection) => ({
      name: text(collection.name) || text(collection.id),
      all: collection.documents === 'all',
    })),
  }
}

const usd = (n: number): string => formatUsd(n)
const tokens = (n: number): string => formatNumber(n)

export const dailyCap = (limits: DailyLimit | null | undefined): number => {
  const cap = Number(limits?.daily_cap_usd)
  return cap > 0 ? cap : 0
}

const utcDay = (ms: number): string => new Date(ms).toISOString().slice(0, 10)

export function todaySpend(
  limits: DailyLimit | null | undefined,
  now: number,
): { spent: number | null; reached: boolean } {
  const asOf = limits?.as_of ? Date.parse(limits.as_of) : Number.NaN
  if (!limits || Number.isNaN(asOf) || utcDay(asOf) !== utcDay(now))
    return { spent: null, reached: false }
  const spent = limits.spent_today_usd
  return { spent: spent == null ? null : Number(spent), reached: limits.limit_reached === true }
}

export function dailyValue(limits: DailyLimit | null | undefined, now: number): string | null {
  if (!limits) return null
  const cap = dailyCap(limits)
  if (!cap) return 'No daily limit'
  const today = todaySpend(limits, now)
  if (today.reached) return 'Used up — resets at midnight UTC'
  if (today.spent == null) return `${usd(cap)} a day`
  return `${usd(today.spent)} of ${usd(cap)} used today`
}

export function boundariesSummary(
  facts: Pick<AgentFacts, 'tokenBudgetMonthly'>,
  limits: DailyLimit | null | undefined,
  now: number,
): string {
  if (facts.tokenBudgetMonthly === 0) return '0 tokens a month — runs are blocked'
  const cap = dailyCap(limits)
  if (cap) {
    const today = todaySpend(limits, now)
    if (today.reached) return 'Daily limit reached'
    if (today.spent == null) return `${usd(cap)} a day`
    return `${usd(today.spent)} of ${usd(cap)} today`
  }
  if (facts.tokenBudgetMonthly != null) return `${tokens(facts.tokenBudgetMonthly)} tokens a month`
  return limits ? 'No daily or monthly cap' : 'No monthly cap'
}

export function scopeItems(facts: Pick<AgentFacts, 'policiedTables' | 'collections'>): string[] {
  return [
    ...facts.policiedTables.map(
      (table) =>
        `${table.name} (table) — ${
          table.rowsVisible != null
            ? `only the ${pluralize(table.rowsVisible, 'row')} you can see`
            : 'filtered by an access policy'
        }`,
    ),
    ...facts.collections.map(
      (collection) =>
        `${collection.name} (SharePoint collection) — ${
          collection.all
            ? 'all documents in the collection'
            : 'only the documents you can open in SharePoint'
        }`,
    ),
  ]
}

export interface FailedSection {
  key: string
  title: string
}
