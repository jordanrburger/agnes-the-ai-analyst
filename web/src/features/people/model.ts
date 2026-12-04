import type { components } from '../../api/schema'
import { currentBrand } from '../../brand'
import { unitListHref } from './peopleView'
import { sinceWord } from '../../patterns/moment'
import { pluralize } from '../../patterns/pluralize'

export interface PersonRef {
  email: string
  user_id: string | null
  name: string | null
}

export interface AgentRef {
  id: string
  name: string
}

export interface AgentBrief {
  id: string
  name: string
  role?: string | null
  description?: string | null
  status?: string | null
  mine?: boolean
  card?: {
    ownership?: {
      kind: string
      via_groups?: AgentRef[]
      via_everyone?: boolean
    }
  } | null
  accountability?: {
    owner?: PersonRef | null
    parent?: AgentRef | null
    children?: AgentRef[]
    leads_unit?: { name: string } | null
    unit_path?: string[] | null
  } | null
  responsibilities?: { text: string }[]
}

export interface Responsibility {
  text: string
  note: string | null
  cadence: string | null
}

export interface AgentResponsibility {
  text: string
  proposed_by_agent: boolean
  approved_by: PersonRef | null
  approved_at: string | null
}

export const AGENT_RESPONSIBILITY_MAX = 300
export const AGENT_RESPONSIBILITIES_MAX = 10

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

export type Away = components['schemas']['AwayOut']

export type PersonGroup = components['schemas']['PersonGroupOut']
export type PeopleGroupRow = components['schemas']['PeopleGroupRow']
export type PeopleGroupList = components['schemas']['PeopleGroupList']
export type PeopleGroupDetail = components['schemas']['PeopleGroupDetail']
export type PeopleGroupMember = components['schemas']['PeopleGroupMember']
export type GroupOrigin = PersonGroup['origin']

export const GROUP_ORIGIN_LABELS: Record<GroupOrigin, string> = {
  google: 'Google Workspace',
  okta: 'Okta',
  microsoft: 'Microsoft Entra ID',
  keboola: 'Keboola',
  get agnes() {
    return currentBrand().full
  },
  directory: 'Directory',
}

export function unitScopeText(path: readonly string[], includeBelow: boolean): string {
  return `${unitLabel(path)} ${includeBelow ? 'and below' : 'only'}`
}

export function groupSourceText(group: {
  origin: GroupOrigin
  unit_path?: readonly string[] | null
  include_below?: boolean | null
}): string {
  if (group.origin === 'directory' && group.unit_path && group.unit_path.length > 0)
    return `${GROUP_ORIGIN_LABELS.directory}: ${unitScopeText(group.unit_path, group.include_below !== false)}`
  return GROUP_ORIGIN_LABELS[group.origin]
}

export const GROUPS_PATH = '/people/groups'

export function groupHref(id: string): string {
  return `${GROUPS_PATH}/${encodeURIComponent(id)}`
}

export interface PersonStatusFields {
  status?: PersonStatus | null
  not_reported_by?: string | null
  not_reported_since?: string | null
}

export function personStatusLabel(
  person: PersonStatusFields,
  now: Date = new Date(),
): string | null {
  if (person.status === 'deactivated') return 'No longer active'
  if (person.status !== 'not_reported') return null
  const by = person.not_reported_by || 'the directory sync provider'
  return person.not_reported_since
    ? `Not reported by ${by} since ${sinceWord(person.not_reported_since, now)}`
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
  operations_count?: number | null
  coverage_reason?: CoverageReason | null
  coverage_detail?: string | null
  away?: Away | null
  matched_views?: readonly string[]
}

export type CoverageReason = 'agent_no_backup' | 'owner_deactivated' | 'no_backup' | 'only_holder'

export type PeopleView =
  | 'everyone'
  | 'my_unit'
  | 'leads'
  | 'agents'
  | 'operations'
  | 'coverage'
  | 'away'

export interface PeopleViewCounts {
  everyone: number
  my_unit: number | null
  leads: number
  agents: number
  operations?: number | null
  coverage?: number | null
  away?: number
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
  groups?: PersonGroup[]
  away?: Away | null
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
  confirmed_by?: PersonRef | null
  confirmed_at?: string | null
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
  return unitListHref(unitParam(path))
}

export function unitPathOf(text: string): string[] {
  return text
    .split('/')
    .map((part) => part.trim())
    .filter((part) => part !== '')
}

export function personName(person: { email: string; name?: string | null }): string {
  return person.name?.trim() || person.email
}

export function firstName(person: Pick<PersonRef, 'name' | 'email'>): string {
  const name = person.name?.trim()
  if (name) return name.split(/\s+/)[0] ?? name
  return person.email.split('@')[0] ?? person.email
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

export function isAgentLed(unit: Pick<UnitNode, 'kind'>): boolean {
  return unit.kind === 'agent_led'
}

export function agentLedUnits(units: readonly UnitNode[]): UnitNode[] {
  return flattenUnits(units).filter((unit) => isAgentLed(unit) && unit.lead)
}

type UnitEntry = { unit?: string | null; unit_path?: readonly string[] | null }

function unitCandidates(name: string, units: readonly UnitNode[]): string[][] {
  return flattenUnits(units)
    .filter((unit) => !isAgentLed(unit) && unit.unit_path.at(-1) === name)
    .map((unit) => [...unit.unit_path])
}

export function scopeUnitPath(entry: UnitEntry, units: readonly UnitNode[]): string[] | null {
  const explicit = (entry.unit_path ?? []).filter(Boolean)
  if (explicit.length > 0) return explicit
  const name = entry.unit
  if (!name?.trim()) return null
  const found = unitCandidates(name, units)
  if (found.length === 0) return [name]
  return found.length === 1 ? (found[0] ?? null) : null
}

export function placedUnitPath(entry: UnitEntry, units: readonly UnitNode[]): string[] | null {
  const explicit = (entry.unit_path ?? []).filter(Boolean)
  if (explicit.length > 0) return explicit
  const name = entry.unit
  if (!name?.trim()) return null
  const found = unitCandidates(name, units)
  const [only, ...others] = found
  if (!only) return [name]
  if (others.length === 0) return [...only]
  const common: string[] = []
  for (const [index, part] of only.entries()) {
    if (!others.every((path) => path[index] === part)) break
    common.push(part)
  }
  return common.length > 0 ? common : null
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

const COVERAGE_WORDS: Record<string, string> = {
  agent_no_backup: 'No backup for this agent',
  owner_deactivated: 'Its owner is no longer active',
  no_backup: 'Responsibilities without a backup',
}

export function coverageWords(item: {
  coverage_reason?: string | null
  coverage_detail?: string | null
}): string | undefined {
  const reason = item.coverage_reason
  if (!reason) return undefined
  if (reason === 'only_holder')
    return item.coverage_detail
      ? `Only person holding ${item.coverage_detail}`
      : 'Only person holding a topic'
  return COVERAGE_WORDS[reason]
}

export function questionsWord(item: { operations_count?: number | null }): string | undefined {
  const count = item.operations_count
  return count ? `${pluralize(count, 'question', 'questions')} this week` : undefined
}

export function lensNote(item: {
  coverage_reason?: string | null
  coverage_detail?: string | null
  operations_count?: number | null
}): string | undefined {
  return [coverageWords(item), questionsWord(item)].filter(Boolean).join(' · ') || undefined
}
