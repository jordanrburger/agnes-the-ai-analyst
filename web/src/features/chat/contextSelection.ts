import type { JsonValue } from '../../api/chatFrames'

export type SelectionWire = Record<string, JsonValue>

export interface SelectionChip {
  label: 'Selected' | 'Picked' | 'Region'
  excerpt: string
  images: { src: string; alt: string }[]
}

const EXCERPT = 160

const text = (value: JsonValue | undefined) => (typeof value === 'string' ? value : '')

const strings = (value: JsonValue | undefined): string[] =>
  Array.isArray(value) ? value.filter((v): v is string => typeof v === 'string') : []

const isRecord = (value: JsonValue | undefined): value is Record<string, JsonValue> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const oneLine = (value: string) => value.replace(/\s+/g, ' ').trim()

const excerptOf = (value: string) => {
  const one = oneLine(value)
  return one.length > EXCERPT ? `${one.slice(0, EXCERPT - 1)}…` : one
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`

const wordlessPick = (wire: SelectionWire) => {
  if (text(wire.image)) return 'chart image'
  if (isRecord(wire.chart) && wire.chart.kind) return 'chart element'
  return text(wire.image_error) ? 'chart image (not captured)' : 'picked element'
}

const wordlessRegion = (wire: SelectionWire) => {
  const images = strings(wire.images)
  const errors = strings(wire.image_errors)
  const queries = strings(wire.queries)
  if (images.length > 0) return `region with ${plural(images.length, 'chart', 'charts')}`
  if (queries.length === 0 && errors.length > 0) {
    return `region with ${plural(errors.length, 'chart', 'charts')} (not captured)`
  }
  return `region with ${plural(queries.length, 'query', 'queries')}`
}

const pickParts = (wire: SelectionWire) => {
  const chart = isRecord(wire.chart) ? wire.chart : null
  const parts = [oneLine(text(wire.text)) || wordlessPick(wire)]
  if (chart && chart.dataset !== undefined && chart.dataset !== null) {
    parts.push(`chart: ${excerptOf(String(chart.dataset))}`)
  }
  if (text(wire.query)) parts.push(`query: ${text(wire.query)}`)
  if (text(wire.section)) parts.push(`under “${excerptOf(text(wire.section))}”`)
  if (text(wire.image)) parts.push('chart image attached')
  else if (text(wire.image_error)) parts.push(`image unavailable (${text(wire.image_error)})`)
  return parts
}

const regionParts = (wire: SelectionWire) => {
  const queries = strings(wire.queries)
  const omitted = typeof wire.queries_omitted === 'number' ? wire.queries_omitted : 0
  const shots = strings(wire.images)
  const missing = strings(wire.image_errors)
  const parts = [oneLine(text(wire.text)) || wordlessRegion(wire)]
  if (queries.length > 0) {
    const more =
      omitted > 0 ? ` (+${omitted} more ${omitted === 1 ? 'query' : 'queries'} omitted)` : ''
    parts.push(`queries: ${queries.join(', ')}${more}`)
  }
  if (shots.length > 0)
    parts.push(`${plural(shots.length, 'chart image', 'chart images')} attached`)
  if (missing.length > 0) parts.push(`${plural(missing.length, 'image', 'images')} unavailable`)
  return parts
}

const imagesOf = (wire: SelectionWire) => {
  const list = wire.kind === 'pick' ? [text(wire.image)] : strings(wire.images)
  return list.filter(Boolean).map((src, i) => ({ src, alt: `Selected chart image ${i + 1}` }))
}

export const describeSelection = (wire: SelectionWire): SelectionChip => {
  if (wire.kind === 'pick') {
    return {
      label: 'Picked',
      excerpt: pickParts(wire).join(' · '),
      images: imagesOf(wire),
    }
  }
  if (wire.kind === 'region') {
    return {
      label: 'Region',
      excerpt: regionParts(wire).join(' · '),
      images: imagesOf(wire),
    }
  }
  return { label: 'Selected', excerpt: text(wire.exact), images: [] }
}

export const quoteOf = (wire: SelectionWire): string => {
  const chip = describeSelection(wire)
  return text(wire.exact) || text(wire.text) || chip.excerpt
}
