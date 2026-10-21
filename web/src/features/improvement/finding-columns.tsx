import { Badge } from '@keboola/design'
import { Timestamp, type Column } from '../../patterns'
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
}

const LEVEL_LABELS: Record<string, string> = {
  topic: 'Conversation Topic',
  category: 'Conversation Category',
}

function percent(value: number | null | undefined): string {
  return typeof value === 'number' ? `${Math.round(value * 100)}%` : '–'
}

function count(value: number | null | undefined): number {
  return typeof value === 'number' ? value : 0
}

export function findingSummary(row: TopicFinding): string {
  const m = row.metrics
  if (row.kind === 'low_success')
    return `${percent(m.success_rate)} succeeded, against ${percent(m.instance_success_rate)} across the instance; ${percent(m.behavioral_share)} of failures were behavioural`
  if (row.kind === 'recurring_missing_knowledge')
    return `${count(m.knowledge_missing)} times people needed knowledge that was not written down, from ${count(m.users)} people`
  return `${count(m.teaching_signals)} times people taught or corrected the assistant, ${m.multiple ?? '–'}× the instance's rate per conversation`
}

export function findingSearchText(row: TopicFinding): string[] {
  return [row.node_name ?? '', FINDING_KIND_LABELS[row.kind], LEVEL_LABELS[row.level] ?? row.level]
}

export const FINDING_COLUMNS: Column<TopicFinding>[] = [
  {
    id: 'node',
    header: 'Where',
    cell: (row) => (
      <>
        {row.node_name ?? 'Not named yet'}{' '}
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
