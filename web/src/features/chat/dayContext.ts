import { formatTimestamp } from '../../patterns/timeFormat'

export interface DayFields {
  kind: 'meeting' | 'issue' | 'documents'
  title: string
  key?: unknown
  start?: unknown
  all_day?: unknown
  url?: unknown
}

export interface DayChip {
  kind: 'meeting' | 'issue' | 'documents'
  label: string
  url: string | null
}

const startTime = (fields: DayFields) =>
  fields.kind !== 'meeting' || fields.all_day || typeof fields.start !== 'string'
    ? ''
    : formatTimestamp(fields.start, { mode: 'absolute' })

export const dayChip = (fields: DayFields): DayChip => {
  const key = fields.kind === 'issue' && typeof fields.key === 'string' ? fields.key : ''
  const url =
    typeof fields.url === 'string' && fields.url.startsWith('https://') ? fields.url : null
  return {
    kind: fields.kind,
    label: [key, fields.title, startTime(fields)].filter(Boolean).join(' · '),
    url,
  }
}

export const DAY_CHIP_TITLE = {
  meeting: 'Asked about this meeting',
  issue: 'Asked about this issue',
  documents: 'Asked about these files',
} as const
