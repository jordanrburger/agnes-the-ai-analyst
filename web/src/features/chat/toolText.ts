import type { JsonValue } from '../../api/chatFrames'
import { maskSecrets, maskSecretText } from './secretMask'

export const PREVIEW_ROWS = 50

export type ResultView =
  | { kind: 'none' }
  | { kind: 'text'; text: string }
  | { kind: 'table'; markdown: string; shown: number; total: number }

const isRecord = (value: JsonValue): value is Record<string, JsonValue> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const envelopeText = (value: JsonValue): string | null => {
  if (!isRecord(value) || !Array.isArray(value.content)) return null
  const texts = value.content.flatMap((item) =>
    isRecord(item) && item.type === 'text' && typeof item.text === 'string' ? [item.text] : [],
  )
  return texts.length > 0 ? texts.join('\n') : null
}

const parseJson = (text: string): JsonValue | undefined => {
  const trimmed = text.trim()
  if (!trimmed.startsWith('{') && !trimmed.startsWith('[')) return undefined
  try {
    const parsed: JsonValue = JSON.parse(trimmed)
    return parsed
  } catch {
    return undefined
  }
}

const cell = (value: JsonValue | undefined): string => {
  const text =
    value === null || value === undefined
      ? ''
      : typeof value === 'string'
        ? value
        : JSON.stringify(value)
  return text.replace(/\|/g, '\\|').replace(/\r?\n/g, ' ')
}

const tableOf = (value: JsonValue): ResultView | null => {
  if (!isRecord(value) || !Array.isArray(value.columns) || !Array.isArray(value.rows)) return null
  const columns = value.columns.map(cell)
  if (columns.length === 0) return null
  const rows = value.rows.filter(Array.isArray)
  const shown = rows.slice(0, PREVIEW_ROWS)
  const markdown = [
    `| ${columns.join(' | ')} |`,
    `| ${columns.map(() => '---').join(' | ')} |`,
    ...shown.map((row) => `| ${columns.map((_, i) => cell(row[i])).join(' | ')} |`),
  ].join('\n')
  return { kind: 'table', markdown, shown: shown.length, total: rows.length }
}

const isMarkdownTable = (text: string) => {
  const lines = text.trim().split('\n')
  return (
    lines.length >= 2 &&
    lines.every((l) => l.trim().startsWith('|')) &&
    /^\|?\s*:?-{3,}/.test(lines[1]?.trim() ?? '')
  )
}

export const resultView = (result: JsonValue | undefined): ResultView => {
  if (result === undefined || result === null) return { kind: 'none' }
  const text = typeof result === 'string' ? result : envelopeText(result)
  const value = text === null ? result : (parseJson(text) ?? text)
  if (typeof value === 'string') {
    if (!value.trim()) return { kind: 'none' }
    if (isMarkdownTable(value)) {
      const total = value.trim().split('\n').length - 2
      return { kind: 'table', markdown: maskSecretText(value), shown: total, total }
    }
    return { kind: 'text', text: maskSecretText(value) }
  }
  return tableOf(value) ?? { kind: 'text', text: JSON.stringify(maskSecrets(value), null, 2) }
}

export const argsText = (args: Record<string, JsonValue>): string =>
  Object.keys(args).length === 0 ? '' : JSON.stringify(maskSecrets(args), null, 2)

export const errorLine = (result: JsonValue | undefined): string => {
  const view = resultView(result)
  const text = view.kind === 'text' ? view.text : ''
  const first = text.split('\n').find((l) => l.trim()) ?? ''
  return first.length > 160 ? `${first.slice(0, 157)}…` : first
}
