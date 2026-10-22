import type { JsonValue } from '../../api/chatFrames'

const isRecord = (value: JsonValue): value is Record<string, JsonValue> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const envelopeText = (value: JsonValue): string | null => {
  if (!isRecord(value) || !Array.isArray(value.content)) return null
  const texts = value.content.flatMap((item) =>
    isRecord(item) && item.type === 'text' && typeof item.text === 'string' ? [item.text] : [],
  )
  return texts.length > 0 ? texts.join('\n') : null
}

const prettyJson = (text: string): string => {
  const trimmed = text.trim()
  if (!trimmed.startsWith('{') && !trimmed.startsWith('[')) return text
  try {
    const parsed: JsonValue = JSON.parse(trimmed)
    return JSON.stringify(parsed, null, 2)
  } catch {
    return text
  }
}

export const jsonText = (value: JsonValue | undefined): string => {
  if (value === undefined || value === null) return ''
  if (typeof value === 'string') return prettyJson(value)
  return envelopeText(value) ?? JSON.stringify(value, null, 2)
}

export const argsText = (args: Record<string, JsonValue>): string =>
  Object.keys(args).length === 0 ? '' : JSON.stringify(args, null, 2)
