import type { components } from '../../api/schema'

export interface PersonRef {
  email: string
  user_id: string | null
  name: string | null
}

export interface AgentRef {
  id: string
  name: string
}

export interface Responsibility {
  text: string
  note: string | null
  cadence: string | null
}

export type EscalationRole = 'owner' | 'backup' | 'manager'

export interface EscalationStep {
  role: EscalationRole
  person: PersonRef
}

export type AlsoOwnsKind = 'metric' | 'decision_domain' | 'curated_domain'

export interface AlsoOwnsItem {
  kind: AlsoOwnsKind
  id: string
  name: string
  href: string | null
}

export type AgentStatus = 'draft' | 'ready'

export type AgentNeeds = 'you' | 'owner'

export interface PeopleAgentFacts {
  description: string | null
  role: string | null
  status: AgentStatus
  trust: string | null
  needs: AgentNeeds | null
}

export type PersonStatus = 'active' | 'deactivated' | 'not_reported'

export interface PersonStatusFields {
  status?: PersonStatus | null
  not_reported_by?: string | null
  not_reported_since?: string | null
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

function statusDate(iso: string): string {
  const at = new Date(iso)
  if (Number.isNaN(at.getTime())) return iso
  return `${at.getUTCDate()} ${MONTHS[at.getUTCMonth()]} ${at.getUTCFullYear()}`
}

export function personStatusLabel(person: PersonStatusFields): string | null {
  if (person.status === 'deactivated') return 'No longer active'
  if (person.status !== 'not_reported') return null
  const by = person.not_reported_by || 'the directory sync provider'
  return person.not_reported_since
    ? `Not reported by ${by} since ${statusDate(person.not_reported_since)}`
    : `Not reported by ${by}`
}

export type PeopleRowKind = 'person' | 'agent'

export interface PeopleSearchRow extends PersonStatusFields {
  kind: PeopleRowKind
  key: string
  name: string | null
  email: string | null
  user_id: string | null
  in_directory: boolean
  title: string | null
  unit: string | null
  unit_path: string[] | null
  manager: PersonRef | null
  accountable: PersonRef | null
  under: AgentRef | null
  responsibilities: Responsibility[]
  matched_responsibility: number | null
  agent_count: number
  agent: PeopleAgentFacts | null
  capabilities?: CapabilityOut[]
  matched_capability?: number | null
}

export type PeopleView = 'everyone' | 'my_unit' | 'leads' | 'agents'

export interface PeopleViewCounts {
  everyone: number
  my_unit: number | null
  leads: number
  agents: number
}

export interface PeopleSearchResponse {
  data: PeopleSearchRow[]
  has_more: boolean
  next_cursor: string | null
  total: number
  directory_empty: boolean
  view_unavailable: 'not_in_directory' | null
  view_counts?: PeopleViewCounts | null
}

export interface UnitNode {
  name: string
  unit_path: string[]
  member_count: number
  agent_count: number
  children: UnitNode[]
  kind?: UnitKind
  unit_id?: string | null
  lead?: AgentRef | null
  accountable?: PersonRef | null
}

export interface UnitTree {
  units: UnitNode[]
}

export interface PersonAgent {
  id: string
  name: string
  description: string | null
  role: string | null
  status: AgentStatus
  trust: string | null
  under: string | null
  unit_path: string[] | null
  shared_group_count: number
  mine: boolean
  needs: AgentNeeds | null
}

export interface DirectoryPersonCard extends PersonStatusFields {
  email: string
  user_id: string | null
  name: string | null
  in_directory: boolean
  unit: string | null
  unit_path: string[] | null
  manager_email: string | null
  title: string | null
  source: string | null
  updated_at: string | null
  field_sources?: Record<string, string> | null
}

export interface DirectoryPerson extends DirectoryPersonCard {
  manager: DirectoryPersonCard | null
  reports: DirectoryPersonCard[]
  job_description: string | null
  job_description_updated_at: string | null
  responsibilities: Responsibility[]
  agents: PersonAgent[]
  private_agent_count: number | null
  helped_count: number | null
  backup: PersonRef | null
  escalation: EscalationStep[]
  also_owns: AlsoOwnsItem[]
  ask_agent: AgentRef | null
  is_self: boolean
  capabilities?: CapabilityOut[]
}

export interface JobDescriptionIn {
  text: string
  responsibilities: Responsibility[]
  help_counts_hidden: boolean
}

export interface JobDescriptionOut {
  user_id: string
  text: string
  responsibilities: Responsibility[]
  help_counts_hidden: boolean
  updated_at: string | null
}

export type UnitSource = 'agent' | 'parent' | 'owner' | 'agent_led'

export interface AgentAccountability {
  owner: PersonRef
  backup: PersonRef | null
  parent: AgentRef | null
  unit_path: string[] | null
  unit_source: UnitSource | null
  escalation: EscalationStep[]
  children: AgentRef[]
  trust: string | null
  leads_unit?: AgentLedUnitRef | null
}

export interface HelpRecordIn {
  what: string
  ref: string | null
  run_id: string | null
}

export type HelpRecordState = 'recorded' | 'confirmed' | 'declined' | 'hidden'

export interface HelpRecordOut {
  id: string
  helper: PersonRef
  helped: PersonRef
  agent: AgentRef
  what: string
  ref: string | null
  state: HelpRecordState
  recorded_at: string
  decided_at: string | null
  session_id: string | null
  run_id: string | null
  you_are: 'helper' | 'helped'
  capability?: CapabilityOut | null
}

export interface HelpRecordList {
  data: HelpRecordOut[]
  has_more: boolean
  next_cursor: string | null
  total: number
}

export interface HelpRecordDecision {
  decision: 'confirm' | 'decline' | 'hide'
  capability_id?: string | null
  new_capability?: string | null
}

export type CorrectionField = 'manager' | 'unit' | 'title' | 'name' | 'other'

export interface CorrectionIn {
  about_email: string
  field: CorrectionField
  proposed: string
  note: string | null
}

export type CorrectionState = 'open' | 'applied' | 'declined'

export interface CorrectionOut {
  id: string
  reporter: PersonRef
  about: PersonRef
  field: string
  current: string | null
  current_source: string | null
  proposed: string
  current_manager?: PersonRef | null
  proposed_manager?: PersonRef | null
  note: string | null
  state: CorrectionState
  decided_by: PersonRef | null
  decided_at: string | null
  created_at: string
}

export interface CorrectionList {
  data: CorrectionOut[]
  has_more: boolean
  next_cursor: string | null
  open_count: number
  total: number
}

export interface CorrectionDecision {
  decision: 'apply' | 'decline'
}

export interface OrphanCandidate {
  role: 'backup' | 'manager'
  person: PersonRef
}

export interface OrphanAgent {
  agent: AgentRef
  status: AgentStatus
  owner: PersonRef
  owner_deactivated_at: string
  candidates: OrphanCandidate[]
}

export interface OrphanList {
  data: OrphanAgent[]
  has_more: boolean
  next_cursor: string | null
}

export const UNIT_SEPARATOR = ' / '

export const JOB_DESCRIPTION_MAX = 20000
export const RESPONSIBILITY_MAX = 20
export const RESPONSIBILITY_TEXT_MAX = 120
export const RESPONSIBILITY_NOTE_MAX = 200
export const RESPONSIBILITY_CADENCE_MAX = 40

export function personHref(email: string): string {
  return `/people/${encodeURIComponent(email)}`
}

export function agentHref(id: string): string {
  return `/agents?open=${encodeURIComponent(id)}`
}

export function askHref(agent: AgentRef): string {
  return `/chat?agent=${encodeURIComponent(agent.id)}`
}

export function unitParam(path: readonly string[]): string {
  return path.join(UNIT_SEPARATOR)
}

export function unitLabel(path: readonly string[] | null | undefined): string {
  return path && path.length > 0 ? unitParam(path) : ''
}

export function unitHref(path: readonly string[]): string {
  return `/people/units?unit=${encodeURIComponent(unitParam(path))}`
}

export function unitPathOf(text: string): string[] {
  return text
    .split('/')
    .map((part) => part.trim())
    .filter((part) => part !== '')
}

export function personName(person: Pick<PersonRef, 'name' | 'email'>): string {
  return person.name?.trim() || person.email
}

export function firstName(person: Pick<PersonRef, 'name' | 'email'>): string {
  const name = person.name?.trim()
  if (name) return name.split(/\s+/)[0] ?? name
  return person.email.split('@')[0] ?? person.email
}

export function alsoOwnsEmpty(person: { is_self: boolean }, first: string): string {
  return person.is_self
    ? 'Nothing else in Agnes names you as its owner yet.'
    : `Nothing else in Agnes names ${first} as its owner yet.`
}

export const ANSWERS_HEADER = 'Responsibilities and Capabilities'

export function answersLabel(chips: readonly Pick<RowChip, 'kind'>[]): string {
  return chips.some((chip) => chip.kind === 'capability') ? ANSWERS_HEADER : 'Responsibilities'
}

export function escalationLine(steps: readonly EscalationStep[]): string {
  return steps.map((step) => personName(step.person)).join(', then ')
}

export function needsWord(needs: AgentNeeds | null, owner: PersonRef | null): string | null {
  if (needs === 'you') return 'Needs you'
  if (needs === 'owner') return owner ? `Needs ${firstName(owner)}` : 'Needs owner'
  return null
}

export function flattenUnits(units: readonly UnitNode[]): UnitNode[] {
  return units.flatMap((unit) => [unit, ...flattenUnits(unit.children)])
}

export function findUnit(units: readonly UnitNode[], param: string): UnitNode | undefined {
  const wanted = unitParam(unitPathOf(param))
  return flattenUnits(units).find((unit) => unitParam(unit.unit_path) === wanted)
}

export function rowName(row: Pick<PeopleSearchRow, 'name' | 'email' | 'key'>): string {
  return row.name?.trim() || row.email || row.key
}

export function orderedResponsibilities(
  row: Pick<PeopleSearchRow, 'responsibilities' | 'matched_responsibility'>,
  limit = 2,
): { item: Responsibility; matched: boolean }[] {
  const matched = row.matched_responsibility
  const all = row.responsibilities.map((item, index) => ({ item, matched: index === matched }))
  const first = all.filter((entry) => entry.matched)
  return [...first, ...all.filter((entry) => !entry.matched)].slice(0, limit)
}

export type OrgNodeKind = PeopleRowKind | 'agent_led'

export interface OrgRowNode {
  key: string
  kind: PeopleRowKind
  row: PeopleSearchRow
  children: OrgNode[]
}

export interface OrgUnitNode {
  key: string
  kind: 'agent_led'
  unit: UnitNode
  children: OrgNode[]
}

export type OrgNode = OrgRowNode | OrgUnitNode

const emailKey = (email: string | null | undefined) => (email ?? '').trim().toLowerCase()

export function orgKey(row: Pick<PeopleSearchRow, 'kind' | 'key' | 'email'>): string {
  return row.kind === 'person' ? `p:${emailKey(row.email ?? row.key)}` : `a:${row.key}`
}

export function unitOrgKey(unit: Pick<UnitNode, 'unit_id' | 'unit_path'>): string {
  return `u:${unit.unit_id ?? unitParam(unit.unit_path)}`
}

export function orgName(node: OrgNode): string {
  return node.kind === 'agent_led' ? node.unit.name : rowName(node.row)
}

function parentKey(
  row: PeopleSearchRow,
  present: ReadonlySet<string>,
  ledBy: ReadonlyMap<string, string>,
): string | null {
  if (row.kind === 'person') {
    const manager = row.manager ? `p:${emailKey(row.manager.email)}` : null
    return manager && present.has(manager) ? manager : null
  }
  const led = row.under ? ledBy.get(row.under.id) : undefined
  if (led) return led
  const parent = row.under ? `a:${row.under.id}` : null
  if (parent && present.has(parent)) return parent
  const accountable = row.accountable ? `p:${emailKey(row.accountable.email)}` : null
  return accountable && present.has(accountable) ? accountable : null
}

const KIND_ORDER: Record<OrgNodeKind, number> = { person: 0, agent_led: 1, agent: 2 }

function byKindThenName(a: OrgNode, b: OrgNode): number {
  if (a.kind !== b.kind) return KIND_ORDER[a.kind] - KIND_ORDER[b.kind]
  return orgName(a).localeCompare(orgName(b))
}

export function isAgentLed(unit: Pick<UnitNode, 'kind'>): boolean {
  return unit.kind === 'agent_led'
}

export function agentLedUnits(units: readonly UnitNode[]): UnitNode[] {
  return flattenUnits(units).filter((unit) => isAgentLed(unit) && unit.lead)
}

function leadKey(unit: Pick<UnitNode, 'lead'>, present: ReadonlySet<string>): string | null {
  const key = unit.lead ? `a:${unit.lead.id}` : null
  return key && present.has(key) ? key : null
}

function accountableKey(
  unit: Pick<UnitNode, 'accountable'>,
  present: ReadonlySet<string>,
): string | null {
  const key = unit.accountable ? `p:${emailKey(unit.accountable.email)}` : null
  return key && present.has(key) ? key : null
}

export function buildOrgTree(
  rows: readonly PeopleSearchRow[],
  agentLed: readonly UnitNode[] = [],
): OrgNode[] {
  const nodes = new Map<string, OrgNode>()
  const ledBy = new Map<string, string>()
  const unitByPath = new Map<string, string>()
  for (const unit of agentLed) {
    if (!unit.lead) continue
    const key = unitOrgKey(unit)
    if (nodes.has(key)) continue
    nodes.set(key, { key, kind: 'agent_led', unit, children: [] })
    ledBy.set(unit.lead.id, key)
    unitByPath.set(unitParam(unit.unit_path), key)
  }
  for (const row of rows) {
    const key = orgKey(row)
    if (!nodes.has(key)) nodes.set(key, { key, kind: row.kind, row, children: [] })
  }
  const present = new Set(nodes.keys())
  const parents = new Map<string, string | null>()
  for (const node of nodes.values())
    parents.set(
      node.key,
      node.kind === 'agent_led'
        ? (leadKey(node.unit, present) ??
            unitByPath.get(unitParam(node.unit.unit_path.slice(0, -1))) ??
            accountableKey(node.unit, present))
        : parentKey(node.row, present, ledBy),
    )
  const loops = (key: string): boolean => {
    const seen = new Set<string>([key])
    let at = parents.get(key) ?? null
    while (at !== null) {
      if (seen.has(at)) return true
      seen.add(at)
      at = parents.get(at) ?? null
    }
    return false
  }
  for (const key of nodes.keys()) if (loops(key)) parents.set(key, null)
  const roots: OrgNode[] = []
  for (const node of nodes.values()) {
    const parent = parents.get(node.key)
    const host = parent ? nodes.get(parent) : undefined
    if (host) host.children.push(node)
    else roots.push(node)
  }
  const sortAll = (list: OrgNode[]) => {
    list.sort(byKindThenName)
    for (const node of list) sortAll(node.children)
  }
  sortAll(roots)
  return roots
}

export type ExpandState = Readonly<Record<string, boolean>>

export function defaultExpanded(kind: OrgNodeKind): boolean {
  return kind === 'person' || kind === 'agent_led'
}

export function isExpanded(state: ExpandState, node: Pick<OrgNode, 'key' | 'kind'>): boolean {
  return state[node.key] ?? defaultExpanded(node.kind)
}

export function toggleExpanded(
  state: ExpandState,
  node: Pick<OrgNode, 'key' | 'kind'>,
): ExpandState {
  return { ...state, [node.key]: !isExpanded(state, node) }
}

export type LinesNode = components['schemas']['ReportingLinesNode']
export type LinesAnswer = components['schemas']['ReportingLines']

export interface LinesTree {
  nodes: ReadonlyMap<string, LinesNode>
  children: ReadonlyMap<string, readonly string[]>
  roots: readonly string[]
}

export function foldName(value: string): string {
  return value.normalize('NFKD').replace(/\p{M}/gu, '').toLowerCase()
}

function linesKey(node: LinesNode): string {
  return foldName(node.name?.trim() || node.email || node.id)
}

function linesOrder(a: LinesNode, b: LinesNode): number {
  if (a.kind !== b.kind) return a.kind === 'person' ? -1 : 1
  const left = linesKey(a)
  const right = linesKey(b)
  if (left !== right) return left < right ? -1 : 1
  return a.id < b.id ? -1 : a.id > b.id ? 1 : 0
}

function topOrder(a: LinesNode, b: LinesNode): number {
  if (a.descendants_count !== b.descendants_count) return b.descendants_count - a.descendants_count
  return linesOrder(a, b)
}

export function linesName(node: Pick<LinesNode, 'name' | 'email' | 'id'>): string {
  return node.name?.trim() || node.email || node.id.replace(/^(person|agent):/, '')
}

export interface LinesPart {
  answer: LinesAnswer | undefined
  at: number
}

export function mergeLines(parts: readonly LinesPart[]): LinesTree {
  const nodes = new Map<string, LinesNode>()
  const seenAt = new Map<string, number>()
  const ordered = [...parts].sort((a, b) => a.at - b.at)
  for (const { answer, at } of ordered) {
    for (const node of answer?.nodes ?? []) {
      const known = nodes.get(node.id)
      const same = known && known.parent_id === node.parent_id
      nodes.set(
        node.id,
        same
          ? { ...node, children_included: known.children_included || node.children_included }
          : node,
      )
      seenAt.set(node.id, at)
    }
  }
  const parentOf = (node: LinesNode) => (node.parent_id ? nodes.get(node.parent_id) : undefined)
  const cut = new Set<string>()
  for (const start of nodes.values()) {
    const trail: LinesNode[] = []
    const onTrail = new Set<string>()
    let at: LinesNode | undefined = start
    while (at && !cut.has(at.id) && !onTrail.has(at.id)) {
      trail.push(at)
      onTrail.add(at.id)
      at = parentOf(at)
    }
    if (at && onTrail.has(at.id)) {
      const loop = trail.slice(trail.indexOf(at))
      const oldest = loop.reduce((a, b) =>
        (seenAt.get(b.id) ?? 0) < (seenAt.get(a.id) ?? 0) ? b : a,
      )
      cut.add(oldest.id)
    }
  }
  const children = new Map<string, LinesNode[]>()
  const roots: LinesNode[] = []
  for (const node of nodes.values()) {
    const parent = cut.has(node.id) ? undefined : parentOf(node)
    if (!parent) roots.push(node)
    else children.set(parent.id, [...(children.get(parent.id) ?? []), node])
  }
  const ids = (list: LinesNode[], order = linesOrder) =>
    [...list].sort(order).map((node) => node.id)
  return {
    nodes,
    children: new Map([...children].map(([id, list]) => [id, ids(list)])),
    roots: ids(roots, topOrder),
  }
}

export function linesOpenByDefault(tree: LinesTree, id: string): boolean {
  return (tree.children.get(id)?.length ?? 0) > 0
}

export function linesChain(tree: LinesTree, id: string | null | undefined): string[] {
  const chain: string[] = []
  const seen = new Set<string>()
  let at = id ? tree.nodes.get(id) : undefined
  while (at && !seen.has(at.id)) {
    seen.add(at.id)
    chain.unshift(at.id)
    at = at.parent_id ? tree.nodes.get(at.parent_id) : undefined
  }
  return chain
}

export function linesVisible(tree: LinesTree, open: (id: string) => boolean): string[] {
  const out: string[] = []
  const walk = (ids: readonly string[]) => {
    for (const id of ids) {
      out.push(id)
      if (open(id)) walk(tree.children.get(id) ?? [])
    }
  }
  walk(tree.roots)
  return out
}

export function lineCounts(node: LinesNode): { reports: number; agents: number | null } {
  if (node.kind === 'agent') return { reports: 0, agents: null }
  return { reports: node.reports_count ?? node.children_count, agents: node.agent_count ?? null }
}

export function linesMissing(node: LinesNode, tree: LinesTree): number {
  return node.children_included
    ? 0
    : node.children_count - (tree.children.get(node.id)?.length ?? 0)
}

export type CapabilityState =
  | 'proposed'
  | 'declared'
  | 'confirmed'
  | 'stale'
  | 'retired'
  | 'dismissed'

export interface CapabilityTopic {
  id: string
  name: string | null
}

export interface CapabilityHolder {
  kind: 'person' | 'agent'
  person: PersonRef | null
  agent: AgentRef | null
  accountable: PersonRef
}

export interface CapabilityOut {
  id: string
  name: string
  description: string | null
  state: CapabilityState
  holder: CapabilityHolder
  topic: CapabilityTopic | null
  confirmations: number
  kinds: string[]
  last_evidence_at: string | null
  holder_agreed_at: string | null
  mine: boolean
}

export interface CapabilityIn {
  name: string
  description: string | null
  topic_id?: string | null
  agent_id: string | null
}

export interface CapabilityUpdate {
  name?: string | null
  description?: string | null
  topic_id?: string | null
  accept?: boolean
}

export interface CapabilityList {
  data: CapabilityOut[]
  has_more: boolean
  next_cursor: string | null
  total: number
}

export type CapabilityEvidenceState = 'open' | 'confirmed' | 'declined'

export interface CapabilityEvidenceAsk {
  evidence_key: string
  kind: string
  holder: CapabilityHolder
  occurred_at: string
  summary: string
  href: string | null
  state: CapabilityEvidenceState
  choices: CapabilityOut[]
  suggested_capability_id: string | null
}

export interface CapabilityEvidenceDecision {
  capability_id: string | null
}

export const CAPABILITY_NAME_MAX = 80
export const CAPABILITY_DESCRIPTION_MAX = 500

const LISTED_STATES: readonly CapabilityState[] = ['confirmed', 'declared', 'stale']

export function listedCapabilities(items: readonly CapabilityOut[]): CapabilityOut[] {
  return LISTED_STATES.flatMap((state) => items.filter((item) => item.state === state))
}

export function proposedCapabilities(items: readonly CapabilityOut[]): CapabilityOut[] {
  return items.filter((item) => item.state === 'proposed')
}

export function holderName(holder: CapabilityHolder): string {
  if (holder.kind === 'agent' && holder.agent) return holder.agent.name
  return personName(holder.person ?? holder.accountable)
}

export type RowChip =
  | { kind: 'capability'; key: string; text: string; matched: true; confirmed: boolean }
  | { kind: 'responsibility'; key: string; text: string; matched: boolean; confirmed: false }

export function matchedCapability(
  row: Pick<PeopleSearchRow, 'capabilities' | 'matched_capability'>,
): CapabilityOut | null {
  const index = row.matched_capability
  if (index === null || index === undefined) return null
  return row.capabilities?.[index] ?? null
}

export function rowChips(
  row: Pick<
    PeopleSearchRow,
    'responsibilities' | 'matched_responsibility' | 'capabilities' | 'matched_capability'
  >,
  limit = 2,
): RowChip[] {
  const capability = matchedCapability(row)
  const lead: RowChip[] = capability
    ? [
        {
          kind: 'capability',
          key: `c:${capability.id}`,
          text: capability.name,
          matched: true,
          confirmed: capability.state === 'confirmed',
        },
      ]
    : []
  const rest: RowChip[] = orderedResponsibilities(row, limit - lead.length).map(
    ({ item, matched }) => ({
      kind: 'responsibility',
      key: `r:${item.text}`,
      text: item.text,
      matched,
      confirmed: false,
    }),
  )
  return [...lead, ...rest]
}

export type UnitKind = 'people' | 'agent_led'

export interface AgentLedUnitRef {
  id: string
  name: string
  unit_path: string[]
  agent_count: number
}
