import type { SelectionWire } from './contextSelection'

export type DockMode = 'off' | 'text' | 'pick' | 'region'

export const DOCK_MODES: readonly DockMode[] = ['off', 'text', 'pick', 'region']
export const DEFAULT_DOCK_MODE: DockMode = 'text'
export const MODE_SETTLE_MS = 300

export const isDockMode = (value: string): value is DockMode =>
  DOCK_MODES.some((mode) => mode === value)

const CAPS = {
  exact: 2000,
  context: 64,
  pickText: 2000,
  regionText: 4000,
  query: 64,
  queries: 10,
  keys: 20,
  key: 200,
  section: 200,
  chartField: 200,
  chartValue: 64,
  rect: 65535,
  queriesOmitted: 10000,
  regionImages: 3,
  imageChars: 2_100_000,
  cellName: 200,
  cellSelector: 300,
  cellText: 200,
} as const

const IMAGE_PREFIX = 'data:image/png;base64,'
const IMAGE_ERRORS: readonly string[] = [
  'blank',
  'tainted',
  'too_large',
  'failed',
  'svg_not_captured',
]
const CHART_KINDS: readonly string[] = ['chartjs', 'echarts', 'svg', 'canvas']
const CHART_KEYS: readonly string[] = ['kind', 'dataset', 'label', 'value']
export const CAPTURE_WINDOW_MS = 6000
const MAX_PENDING_CAPTURES = 8

type Raw = Record<string, unknown>

const isRaw = (value: unknown): value is Raw =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const isText = (value: unknown, max: number, allowEmpty: boolean): value is string =>
  typeof value === 'string' && value.length <= max && (allowEmpty || /\S/.test(value))

const textList = (value: unknown, maxItems: number, maxLen: number): string[] | null => {
  if (value === undefined || value === null) return []
  if (!Array.isArray(value) || value.length > maxItems) return null
  const out: string[] = []
  for (const item of value) {
    if (typeof item !== 'string' || item.length > maxLen) return null
    if (/\S/.test(item)) out.push(item)
  }
  return out
}

const isImage = (value: unknown): value is string =>
  typeof value === 'string' && value.startsWith(IMAGE_PREFIX) && value.length <= CAPS.imageChars

const isImageError = (value: unknown): value is string =>
  typeof value === 'string' && IMAGE_ERRORS.includes(value)

const boundedList = (value: unknown, ok: (item: unknown) => item is string): string[] | null => {
  if (value === undefined || value === null) return []
  if (!Array.isArray(value) || value.length > CAPS.regionImages) return null
  const out: string[] = []
  for (const item of value) {
    if (!ok(item)) return null
    out.push(item)
  }
  return out
}

const readChart = (value: unknown): { ok: boolean; value: Raw | null } => {
  if (value === null || value === undefined) return { ok: true, value: null }
  if (!isRaw(value)) return { ok: false, value: null }
  if (typeof value.kind !== 'string' || !CHART_KINDS.includes(value.kind))
    return { ok: false, value: null }
  if (Object.keys(value).some((key) => !CHART_KEYS.includes(key))) return { ok: false, value: null }
  const out: Raw = { kind: value.kind }
  if (value.dataset !== undefined && value.dataset !== null) {
    if (!isText(value.dataset, CAPS.chartField, true)) return { ok: false, value: null }
    out.dataset = value.dataset
  }
  if (value.label !== undefined && value.label !== null) {
    if (typeof value.label === 'number' && Number.isFinite(value.label)) out.label = value.label
    else if (isText(value.label, CAPS.chartField, true)) out.label = value.label
    else return { ok: false, value: null }
  }
  if (value.value !== undefined && value.value !== null) {
    if (typeof value.value === 'number') {
      if (!Number.isFinite(value.value)) return { ok: false, value: null }
      out.value = value.value
    } else if (isText(value.value, CAPS.chartValue, true)) {
      out.value = value.value
    } else {
      return { ok: false, value: null }
    }
  }
  return { ok: true, value: out }
}

const RECT_FIELDS = ['x', 'y', 'width', 'height'] as const

const readRect = (value: unknown): Raw | null => {
  if (!isRaw(value) || Object.keys(value).length !== 4) return null
  const out: Raw = {}
  for (const name of RECT_FIELDS) {
    const n = value[name]
    if (typeof n !== 'number' || !Number.isInteger(n) || n < 0 || n > CAPS.rect) return null
    out[name] = n
  }
  return out
}

const CELL_KEYS: readonly string[] = [
  'selector',
  'query',
  'result',
  'key_field',
  'key',
  'field',
  'format',
  'source',
  'text',
  'separators',
  'row',
]
const CELL_FORMATS: readonly string[] = ['number', 'percent', 'currency', 'text']
const CELL_SOURCES: readonly string[] = ['component', 'author', 'static']

const optionalText = (value: unknown, max: number): boolean =>
  value === undefined || value === null || isText(value, max, false)

const isCellKey = (value: unknown): boolean =>
  value === undefined ||
  value === null ||
  typeof value === 'boolean' ||
  (typeof value === 'number' && Number.isFinite(value)) ||
  isText(value, CAPS.key, true)

const readCell = (value: unknown, query: unknown): { ok: boolean; value: Raw | null } => {
  if (value === undefined || value === null) return { ok: true, value: null }
  if (!isRaw(value) || Object.keys(value).some((key) => !CELL_KEYS.includes(key)))
    return { ok: false, value: null }
  if (value.query !== query || !isText(value.field, CAPS.cellName, false))
    return { ok: false, value: null }
  if (!optionalText(value.key_field, CAPS.cellName) || !isCellKey(value.key))
    return { ok: false, value: null }
  if (value.result !== undefined && value.result !== null) {
    if (typeof value.result !== 'string' || !/^[A-Za-z0-9_-]{1,64}$/.test(value.result))
      return { ok: false, value: null }
  }
  if (value.format !== undefined && value.format !== null) {
    if (typeof value.format !== 'string' || !CELL_FORMATS.includes(value.format))
      return { ok: false, value: null }
  }
  if (typeof value.source !== 'string' || !CELL_SOURCES.includes(value.source))
    return { ok: false, value: null }
  if (value.selector !== undefined && !isText(value.selector, CAPS.cellSelector, true))
    return { ok: false, value: null }
  if (value.text !== undefined && !isText(value.text, CAPS.cellText, true))
    return { ok: false, value: null }
  if (
    value.separators !== undefined &&
    (typeof value.separators !== 'string' || value.separators.length !== 2)
  )
    return { ok: false, value: null }
  if (
    value.row !== undefined &&
    value.row !== null &&
    (typeof value.row !== 'number' || !Number.isInteger(value.row) || value.row < 0)
  )
    return { ok: false, value: null }
  const out: Raw = {}
  for (const key of CELL_KEYS) if (value[key] !== undefined) out[key] = value[key]
  return { ok: true, value: out }
}

const readSelect = (data: Raw): SelectionWire | null => {
  if (!isText(data.exact, CAPS.exact, false)) return null
  const prefix = typeof data.prefix === 'string' ? data.prefix : ''
  const suffix = typeof data.suffix === 'string' ? data.suffix : ''
  if (prefix.length > CAPS.context || suffix.length > CAPS.context) return null
  return { exact: data.exact, prefix, suffix }
}

const readPick = (data: Raw): SelectionWire | null => {
  if (data.capture_id !== undefined && typeof data.capture_id !== 'string') return null
  const text = data.text ?? ''
  if (!isText(text, CAPS.pickText, true)) return null
  const query = data.query === undefined ? null : data.query
  if (query !== null && !isText(query, CAPS.query, false)) return null
  const keys = textList(data.keys, CAPS.keys, CAPS.key)
  if (keys === null) return null
  const chart = readChart(data.chart)
  if (!chart.ok) return null
  const section = data.section ?? ''
  if (!isText(section, CAPS.section, true)) return null
  const image = data.image === undefined ? null : data.image
  const imageError = data.image_error === undefined ? null : data.image_error
  if (image !== null && !isImage(image)) return null
  if (imageError !== null && !isImageError(imageError)) return null
  if (image !== null && imageError !== null) return null
  if (!/\S/.test(text) && !query && !chart.value && !image && !imageError) return null
  const cell = readCell(data.binding, query)
  return {
    kind: 'pick',
    text,
    query,
    keys,
    chart: chart.value,
    section,
    ...(cell.value ? { binding: cell.value } : {}),
    ...(image ? { image } : {}),
    ...(imageError ? { image_error: imageError } : {}),
  }
}

const readRegion = (data: Raw): SelectionWire | null => {
  if (data.capture_id !== undefined && typeof data.capture_id !== 'string') return null
  const rect = readRect(data.rect)
  if (!rect) return null
  const text = data.text ?? ''
  if (!isText(text, CAPS.regionText, true)) return null
  const queries = textList(data.queries, CAPS.queries, CAPS.query)
  const keys = textList(data.keys, CAPS.keys, CAPS.key)
  if (queries === null || keys === null) return null
  const omitted = data.queries_omitted ?? 0
  if (
    typeof omitted !== 'number' ||
    !Number.isInteger(omitted) ||
    omitted < 0 ||
    omitted > CAPS.queriesOmitted
  )
    return null
  const images = boundedList(data.images, isImage)
  const imageErrors = boundedList(data.image_errors, isImageError)
  if (images === null || imageErrors === null) return null
  if (!/\S/.test(text) && queries.length === 0 && images.length === 0 && imageErrors.length === 0)
    return null
  return {
    kind: 'region',
    rect,
    text,
    queries,
    queries_omitted: omitted,
    keys,
    ...(images.length > 0 ? { images } : {}),
    ...(imageErrors.length > 0 ? { image_errors: imageErrors } : {}),
  }
}

const KIND_MODE: Readonly<Record<string, DockMode>> = {
  'ask-select': 'text',
  'ask-pick': 'pick',
  'ask-region': 'region',
}

const READERS: Readonly<Record<string, (data: Raw) => SelectionWire | null>> = {
  'ask-select': readSelect,
  'ask-pick': readPick,
  'ask-region': readRegion,
}

export interface PendingCapture {
  id: string
  at: number
}

export interface FrameContext {
  mode: DockMode
  staged: boolean
  acting: boolean
  now: number
}

export interface FrameOutcome {
  pending: readonly PendingCapture[]
  selection: SelectionWire | null
}

const fresh = (pending: readonly PendingCapture[], now: number) =>
  pending.filter((capture) => now - capture.at <= CAPTURE_WINDOW_MS)

export const acceptFrame = (
  pending: readonly PendingCapture[],
  data: unknown,
  ctx: FrameContext,
): FrameOutcome => {
  const none = { pending, selection: null }
  if (!isRaw(data) || typeof data.type !== 'string') return none
  if (data.type === 'ask-capture-start') {
    const id = data.id
    if ((ctx.mode !== 'pick' && ctx.mode !== 'region') || typeof id !== 'string') return none
    if (!id || id.length > 64 || ctx.staged || !ctx.acting) return none
    const kept = [
      ...fresh(pending, ctx.now).filter((capture) => capture.id !== id),
      { id, at: ctx.now },
    ]
    return { pending: kept.slice(-MAX_PENDING_CAPTURES), selection: null }
  }
  const need = Object.prototype.hasOwnProperty.call(KIND_MODE, data.type)
    ? KIND_MODE[data.type]
    : undefined
  const read = Object.prototype.hasOwnProperty.call(READERS, data.type)
    ? READERS[data.type]
    : undefined
  if (!need || need !== ctx.mode || !read) return none
  let rest = pending
  if (data.type === 'ask-select') {
    if (ctx.staged || !ctx.acting) return none
  } else {
    const id = data.capture_id
    if (typeof id !== 'string') return none
    const found = pending.find((capture) => capture.id === id)
    rest = fresh(pending, ctx.now).filter((capture) => capture.id !== id)
    if (!found || ctx.now - found.at > CAPTURE_WINDOW_MS) return { pending: rest, selection: null }
  }
  if (ctx.staged) return { pending: rest, selection: null }
  return { pending: rest, selection: read(data) }
}

export const withTarget = (
  wire: SelectionWire,
  target: { ref: string; version: number },
): SelectionWire => ({ ...wire, target: { artifact: target.ref, version: target.version } })

export const selectionTarget = (
  wire: SelectionWire,
): { artifact: string; version: number } | null => {
  const target = wire.target
  if (!isRaw(target)) return null
  return typeof target.artifact === 'string' && typeof target.version === 'number'
    ? { artifact: target.artifact, version: target.version }
    : null
}
