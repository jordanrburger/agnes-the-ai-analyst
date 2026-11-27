import type { PickerItem } from '../../../patterns'
import type { DataSourceChoices } from './agentData'

const OPEN_END = /(?:\bfrom|\bjoin|,)\s*$/i
const NOISE = /'(?:[^']|'')*'|--[^\n]*|\/\*[\s\S]*?\*\//g
const NAMES = /"((?:[^"]|"")+)"|([A-Za-z_][A-Za-z0-9_$]*)/g

export function quotedName(name: string): string {
  return `"${name.replace(/"/g, '""')}"`
}

export function withTable(sql: string, name: string): string {
  const quoted = quotedName(name)
  const kept = sql.replace(/\s+$/, '')
  if (kept === '') return `SELECT *\nFROM ${quoted}`
  return OPEN_END.test(kept) ? `${kept} ${quoted}` : `${kept}\n${quoted}`
}

export function namesIn(sql: string): Set<string> {
  const out = new Set<string>()
  for (const match of sql.replace(NOISE, ' ').matchAll(NAMES)) {
    const name = match[1] !== undefined ? match[1].replace(/""/g, '"') : match[2]
    if (name) out.add(name.toLowerCase())
  }
  return out
}

export function tablesIn(sql: string, choices: DataSourceChoices | undefined): PickerItem[] {
  if (!choices || choices.tables.state !== 'ready' || !sql.trim()) return []
  const names = namesIn(sql)
  return choices.tables.items.filter((item) =>
    names.has((choices.queryNames.get(item.id) ?? item.id).toLowerCase()),
  )
}

export function tablesLine(sql: string, choices: DataSourceChoices | undefined): string | null {
  if (!choices || choices.tables.state === 'loading') return null
  if (choices.tables.state === 'failed') return 'The tables you can read could not be loaded.'
  const found = tablesIn(sql, choices)
  if (found.length > 0) return found.map((item) => item.name).join(', ')
  return sql.trim()
    ? 'None of the tables you can read. Check the table names, or use Insert a table.'
    : 'None yet. Use Insert a table to start the query.'
}
