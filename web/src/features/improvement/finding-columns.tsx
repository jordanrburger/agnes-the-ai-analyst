import { Badge } from '@keboola/design'
import { AppLink, InfoTip, Timestamp, type Column } from '../../patterns'
import { proposalPath } from './paths'
import type { TopicFinding } from './types'

const STATUS_LABELS: Record<TopicFinding['status'], string> = {
  open: 'Open',
  acted: 'Acted on',
  dismissed: 'Dismissed',
  resolved: 'Resolved',
}

export function isLive(row: TopicFinding): boolean {
  return row.status === 'open' || row.status === 'acted'
}

export const FINDING_KIND_LABELS: Record<TopicFinding['kind'], string> = {
  low_success: 'Low success',
  recurring_missing_knowledge: 'Recurring missing knowledge',
  repeated_teaching: 'Repeated teaching',
  agent_low_success: 'Agent low success',
}

const LEVEL_LABELS: Record<string, string> = {
  topic: 'Conversation Topic',
  category: 'Conversation Category',
  agent: 'Agent',
}

type Rule = keyof NonNullable<TopicFinding['qualification']>['rules']

const RULE_LABELS: Record<Rule, string> = {
  across_topics: 'its failures sit in a single Topic',
  not_explained: 'a knowledge or skill proposal on the same conversations comes first',
  many_people: 'too few people, or one person holds more than a third of the failures',
  editable: 'its instructions cannot be edited from here',
}

export function subjectName(row: TopicFinding): string {
  return row.node_name ?? row.agent_name ?? 'Not named yet'
}

type Summarized = Pick<TopicFinding, 'kind' | 'metrics' | 'qualification'>

function qualificationSummary(row: Summarized): string {
  const q = row.qualification
  if (!q) return ''
  if (q.qualifies) return ' It qualifies for an Instruction Proposal.'
  const failed = (Object.keys(RULE_LABELS) as Rule[]).filter((rule) => !q.rules[rule])
  return ` Not ready for an Instruction Proposal: ${failed.map((rule) => RULE_LABELS[rule]).join('; ')}.`
}

function percent(value: number | null | undefined): string {
  return typeof value === 'number' ? `${Math.round(value * 100)}%` : '–'
}

function count(value: number | null | undefined): number {
  return typeof value === 'number' ? value : 0
}

export function findingSummary(row: Summarized): string {
  const m = row.metrics
  if (row.kind === 'agent_low_success')
    return `${percent(m.success_rate)} succeeded, against ${percent(m.instance_success_rate)} for the rest of the instance on the same Topics; ${percent(m.behavioral_share)} of failures were misunderstandings, incomplete or poor answers.${qualificationSummary(row)}`
  if (row.kind === 'low_success')
    return `${percent(m.success_rate)} succeeded, against ${percent(m.instance_success_rate)} across the instance; ${percent(m.behavioral_share)} of failures were behavioural`
  if (row.kind === 'recurring_missing_knowledge')
    return `${count(m.knowledge_missing)} times people needed knowledge that was not written down, from ${count(m.users)} people`
  return `${count(m.teaching_signals)} times people taught or corrected the assistant, ${m.multiple ?? '–'}× the instance's rate per conversation`
}

export function findingSearchText(row: TopicFinding): string[] {
  return [
    row.node_name ?? '',
    row.agent_name ?? '',
    FINDING_KIND_LABELS[row.kind],
    LEVEL_LABELS[row.level] ?? row.level,
  ]
}

export const FINDING_COLUMNS: Column<TopicFinding>[] = [
  {
    id: 'node',
    header: 'Where',
    cell: (row) => (
      <>
        {subjectName(row)}{' '}
        <Badge variant="pill" color="gray-inverse">
          {LEVEL_LABELS[row.level] ?? row.level}
        </Badge>
      </>
    ),
  },
  { id: 'kind', header: 'Finding', cell: (row) => FINDING_KIND_LABELS[row.kind] },
  { id: 'what', header: 'What it found', cell: findingSummary },
  {
    id: 'evidence',
    header: 'Sample conversations',
    headTitle: 'Conversations behind the finding, newest first, up to ten',
    compact: 'hide',
    cell: (row) => row.evidence.length,
  },
  { id: 'detected', header: 'Found', cell: (row) => <Timestamp value={row.detected_at} /> },
  {
    id: 'held',
    header: 'Last held',
    headTitle: 'The last daily check that found the condition still true',
    compact: 'hide',
    cell: (row) => <Timestamp value={row.window_end} />,
  },
]

export const CLOSED_FINDING_COLUMNS: Column<TopicFinding>[] = [
  ...FINDING_COLUMNS.filter((column) => column.id !== 'held'),
  { id: 'status', header: 'Closed as', cell: (row) => STATUS_LABELS[row.status] },
  { id: 'updated', header: 'Updated', cell: (row) => <Timestamp value={row.updated_at} /> },
]

const ROUTE_LABELS: Record<NonNullable<TopicFinding['routing']>['route'], string> = {
  skill: 'Skill proposal',
  memory: 'Left with memory',
  held: 'Draft refused',
}

const PROBLEM_TEXT: Record<string, string> = {
  incomplete_draft: 'The draft came back incomplete.',
  copies_conversation: 'The draft repeated text from the conversations, so it was not proposed.',
  unusable_output: 'The drafting call returned nothing usable.',
}

function skillCell(row: TopicFinding) {
  const routing = row.routing
  if (!routing) return '–'
  const text = ROUTE_LABELS[routing.route]
  const detail = [routing.reason, routing.problem ? PROBLEM_TEXT[routing.problem] : '']
    .filter(Boolean)
    .join(' ')
  return (
    <span className="tw:inline-flex tw:items-center tw:gap-1">
      {row.proposal_id ? <AppLink href={proposalPath(row.proposal_id)}>{text}</AppLink> : text}
      {detail && <InfoTip label={`Why: ${text}`}>{detail}</InfoTip>}
    </span>
  )
}

export const SKILL_COLUMN: Column<TopicFinding> = {
  id: 'skill',
  header: 'Skill',
  headTitle:
    'For low success in a Conversation Topic: whether the failures point at a missing procedure',
  cell: skillCell,
}

export function withSkillColumn(
  columns: Column<TopicFinding>[],
  on: boolean,
): Column<TopicFinding>[] {
  if (!on) return columns
  const at = columns.findIndex((column) => column.id === 'what') + 1
  return [...columns.slice(0, at), SKILL_COLUMN, ...columns.slice(at)]
}
