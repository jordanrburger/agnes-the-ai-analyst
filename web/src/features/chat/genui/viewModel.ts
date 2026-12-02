import type {
  ChecklistBlock,
  CompareBlock,
  ControlBlock,
  ScheduleBlock,
  TabsBlock,
  View,
  ViewBlock,
  ViewCell,
  ViewRow,
} from './schema'
import { weekday } from '../../../patterns/moment'
import { formatDay } from '../../../patterns/timeFormat'
import { controlsOf } from './schema'
import type { ViewValue, ViewValues } from './viewState'

export const ALL = '__all__'

const MAX_NAMED = 8

const isoToday = (now: Date) =>
  `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`

export const walk = (blocks: readonly ViewBlock[]): ViewBlock[] =>
  blocks.flatMap((block) =>
    block.type === 'tabs'
      ? [block, ...block.tabs.flatMap((tab) => walk(tab.blocks))]
      : block.type === 'section'
        ? [block, ...walk(block.blocks)]
        : [block],
  )

export const optionKey = (value: ViewCell): string => JSON.stringify(value)

export const scheduleDefault = (block: ScheduleBlock, now = new Date()): string => {
  const dates = block.days.map((day) => day.date)
  if (block.start && dates.includes(block.start)) return block.start
  const today = isoToday(now)
  return dates.includes(today) ? today : (dates[0] ?? today)
}

const controlDefault = (control: ControlBlock): string | null => {
  if (control.kind === 'search') return typeof control.default === 'string' ? control.default : ''
  if (control.default === undefined)
    return control.kind === 'segmented' ? optionKey(control.options?.[0]?.value ?? null) : ALL
  return optionKey(control.default)
}

export const defaultValue = (block: ViewBlock, now = new Date()): ViewValue | undefined => {
  switch (block.type) {
    case 'checklist':
      return block.items.filter((item) => item.done).map((item) => item.id)
    case 'compare':
      return null
    case 'schedule':
      return scheduleDefault(block, now)
    case 'tabs':
      return '0'
    case 'control':
      return controlDefault(block)
    default:
      return undefined
  }
}

const keyOf = (block: ViewBlock): string | null =>
  block.type === 'checklist' ||
  block.type === 'compare' ||
  block.type === 'schedule' ||
  block.type === 'tabs' ||
  block.type === 'control'
    ? block.id
    : null

export const valueOf = (block: ViewBlock, values: ViewValues, now = new Date()): ViewValue => {
  const key = keyOf(block)
  if (key && Object.prototype.hasOwnProperty.call(values, key)) return values[key] ?? null
  return defaultValue(block, now) ?? null
}

const same = (a: ViewValue | undefined, b: ViewValue | undefined) =>
  JSON.stringify(a ?? null) === JSON.stringify(b ?? null)

const localDay = (iso: string) => {
  const [y, m, d] = iso.split('-').map(Number)
  return new Date(y ?? 1970, (m ?? 1) - 1, d ?? 1)
}

export const dayText = (iso: string, style: 'full' | 'weekday' | 'day', now = new Date()) => {
  const at = localDay(iso)
  if (style === 'day') return String(at.getDate())
  return style === 'weekday' ? weekday(at) : formatDay(at, now)
}

const quoted = (labels: readonly string[]) => {
  const named = labels.slice(0, MAX_NAMED).map((label) => `“${label}”`)
  const more = labels.length > MAX_NAMED ? ` and ${labels.length - MAX_NAMED} more` : ''
  return `${named.join(', ')}${more}`
}

const checklistWords = (block: ChecklistBlock, value: ViewValue) => {
  const done = new Set(Array.isArray(value) ? value : [])
  const labels = block.items.filter((item) => done.has(item.id)).map((item) => item.label)
  return labels
}

const controlLabel = (control: ControlBlock, value: ViewValue): string => {
  if (control.kind === 'search') return typeof value === 'string' ? value : ''
  if (value === ALL || value === null) return 'All'
  return control.options?.find((option) => optionKey(option.value) === value)?.label ?? ''
}

export const readableValue = (block: ViewBlock, value: ViewValue): string => {
  switch (block.type) {
    case 'checklist':
      return quoted(checklistWords(block, value)) || 'nothing'
    case 'compare':
      return block.options.find((option) => option.id === value)?.name ?? ''
    case 'schedule':
      return typeof value === 'string' ? dayText(value, 'full') : ''
    case 'tabs':
      return block.tabs[Number(value)]?.label ?? ''
    case 'control':
      return controlLabel(block, value)
    default:
      return ''
  }
}

const describeOne = (block: ViewBlock, value: ViewValue): string => {
  switch (block.type) {
    case 'checklist': {
      const done = checklistWords(block, value)
      const name = block.title ? `“${block.title}”` : 'checklist'
      return done.length === 0
        ? `${name}: nothing ticked`
        : `${name}: ticked ${done.length} of ${block.items.length} (${quoted(done)})`
    }
    case 'compare':
      return value
        ? `picked “${readableValue(block, value)}”${block.title ? ` in “${block.title}”` : ''}`
        : 'no option picked'
    case 'control':
      return block.kind === 'search'
        ? value
          ? `${block.label} search “${readableValue(block, value)}”`
          : `${block.label} search cleared`
        : `${block.label}: ${readableValue(block, value)}`
    default:
      return ''
  }
}

export const describeView = (view: View, values: ViewValues, now = new Date()): string =>
  walk(view.blocks)
    .flatMap((block) => {
      const key = keyOf(block)
      if (!key || !Object.prototype.hasOwnProperty.call(values, key)) return []
      const value = values[key] ?? null
      if (same(value, defaultValue(block, now))) return []
      const words = describeOne(block, value)
      return words ? [words] : []
    })
    .join('; ')

const PLACEHOLDER = /\{([A-Za-z0-9_-]{1,64})\}/g

export const withReplies = (
  view: View,
  values: ViewValues,
  replies: readonly string[],
  now = new Date(),
): ViewValues => {
  if (replies.length === 0) return values
  const plain = (text: string) => text.replace(/\s+/g, ' ').trim()
  let out = values
  for (const block of walk(view.blocks)) {
    if (block.type !== 'compare' || !block.choose) continue
    const choose = block.choose
    const chosen = replies
      .map((reply) =>
        block.options.find(
          (option) =>
            plain(fillPrompt(choose.prompt, view, values, { choice: option.name }, now)) === reply,
        ),
      )
      .filter((option) => option !== undefined)
      .at(-1)
    if (chosen && out[block.id] !== chosen.id) out = { ...out, [block.id]: chosen.id }
  }
  return out
}

export const fillPrompt = (
  prompt: string,
  view: View,
  values: ViewValues,
  extra: Readonly<Record<string, string>> = {},
  now = new Date(),
): string => {
  const byId = new Map<string, ViewBlock>()
  for (const block of walk(view.blocks)) {
    const key = keyOf(block)
    if (key && block.type !== 'schedule' && block.type !== 'tabs') byId.set(key, block)
  }
  return prompt.replace(PLACEHOLDER, (whole, id: string) => {
    if (id in extra) return extra[id] ?? whole
    const block = byId.get(id)
    if (!block) return whole
    return readableValue(block, valueOf(block, values, now)) || whole
  })
}

export const hasUnfilled = (prompt: string) => /\{[A-Za-z0-9_-]{1,64}\}/.test(prompt)

const textOfRow = (row: ViewRow) =>
  Object.values(row)
    .map((value) => (value === null ? '' : String(value)))
    .join(' ')
    .toLowerCase()

const cellString = (value: unknown) =>
  value === null || value === undefined ? '' : String(value).trim().toLowerCase()

const parsedOption = (value: ViewValue): unknown => {
  if (typeof value !== 'string') return null
  try {
    return JSON.parse(value) as unknown
  } catch {
    return value
  }
}

export interface ActiveFilter {
  control: ControlBlock
  value: ViewValue
}

export const activeFilters = (
  view: View,
  values: ViewValues,
  bound: readonly string[] | undefined,
  keys: ReadonlySet<string>,
): ActiveFilter[] =>
  controlsOf(view.blocks).flatMap((control) => {
    const listed = bound?.includes(control.id)
    const applies =
      listed ??
      (control.kind === 'search' ? true : control.field !== undefined && keys.has(control.field))
    if (!applies) return []
    const value = valueOf(control, values)
    if (control.kind === 'search')
      return typeof value === 'string' && value.trim() ? [{ control, value }] : []
    return value === ALL || value === null || parsedOption(value) === null
      ? []
      : [{ control, value }]
  })

export const filterRows = <T>(
  rows: readonly T[],
  rowOf: (item: T) => ViewRow,
  filters: readonly ActiveFilter[],
): T[] =>
  filters.length === 0
    ? [...rows]
    : rows.filter((item) => {
        const row = rowOf(item)
        return filters.every(({ control, value }) => {
          if (control.kind === 'search')
            return textOfRow(row).includes(String(value).trim().toLowerCase())
          const field = control.field ?? ''
          return cellString(row[field]) === cellString(parsedOption(value))
        })
      })

export const tabValue = (block: TabsBlock, value: ViewValue) => {
  const at = Number(value)
  return Number.isInteger(at) && at >= 0 && at < block.tabs.length ? String(at) : '0'
}

export const comparePicked = (block: CompareBlock, value: ViewValue) =>
  typeof value === 'string' && block.options.some((option) => option.id === value) ? value : null
