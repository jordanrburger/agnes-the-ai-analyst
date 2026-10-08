// Export and import of the settings an instance changed from their defaults.
// The file is nested like instance.yaml with JSON values, so it round-trips exactly.

import type { SettingItem, SettingValue } from '../../patterns/settingsParts'

type Tree = { [key: string]: Tree | { leaf: SettingValue } }

const isLeaf = (node: Tree | { leaf: SettingValue }): node is { leaf: SettingValue } =>
  Object.prototype.hasOwnProperty.call(node, 'leaf') && Object.keys(node).length === 1

/** Settings changed on this instance, skipping secrets and anything the server pins. */
export function exportable(items: SettingItem[]): SettingItem[] {
  return items.filter((i) => i.source === 'changed' && i.kind !== 'secret' && !i.lockedReason)
}

export function exportText(items: SettingItem[], instanceName: string, today: string): string {
  const lines = [
    '# Settings changed from their defaults on this instance',
    `# Exported ${today} from ${instanceName || 'this instance'}. Secrets are not included.`,
  ]
  const tree: Tree = {}
  for (const item of exportable(items)) {
    const parts = item.key.split('.')
    let node: Tree = tree
    for (const part of parts.slice(0, -1)) {
      const next = node[part]
      if (!next || isLeaf(next)) node[part] = {}
      node = node[part] as Tree
    }
    node[parts[parts.length - 1] as string] = { leaf: item.value }
  }
  const write = (node: Tree, indent: string) => {
    for (const [key, child] of Object.entries(node)) {
      if (isLeaf(child)) lines.push(`${indent}${key}: ${JSON.stringify(child.leaf)}`)
      else {
        lines.push(`${indent}${key}:`)
        write(child, `${indent}  `)
      }
    }
  }
  write(tree, '')
  return lines.join('\n')
}

export class ImportError extends Error {}

/** Read an exported file (or JSON) into dotted key → value. */
export function parseImport(source: string, known: Set<string>): Record<string, SettingValue> {
  const src = source.replace(/\r\n/g, '\n').trim()
  if (!src) throw new ImportError('The file is empty.')
  const flat: Record<string, SettingValue> = {}
  if (src.startsWith('{')) {
    let parsed: unknown
    try {
      parsed = JSON.parse(src)
    } catch {
      throw new ImportError("This isn't valid JSON.")
    }
    const walk = (node: unknown, prefix: string) => {
      for (const [k, v] of Object.entries(node as Record<string, unknown>)) {
        const key = prefix ? `${prefix}.${k}` : k
        if (v && typeof v === 'object' && !Array.isArray(v) && !known.has(key)) walk(v, key)
        else flat[key] = v as SettingValue
      }
    }
    walk(parsed, '')
    return flat
  }
  const stack: { indent: number; key: string }[] = []
  src.split('\n').forEach((raw, i) => {
    const trimmed = raw.trim()
    if (!trimmed || trimmed.startsWith('#')) return
    if (/^\t/.test(raw)) throw new ImportError(`Line ${i + 1} is indented with a tab. Use spaces.`)
    const indent = (raw.match(/^ */)?.[0] ?? '').length
    // Keys may contain ":" (e.g. card ids), so split at ": " or a trailing ":".
    const m = trimmed.match(/^(.+?):(?:\s+(.*)|\s*)$/)
    if (!m || m[1] === undefined) throw new ImportError(`Line ${i + 1} isn't a “key: value” line.`)
    while (stack.length && (stack[stack.length - 1]?.indent ?? -1) >= indent) stack.pop()
    const key = m[1].trim()
    const path = [...stack.map((s) => s.key), key].join('.')
    if (m[2] === undefined || m[2] === '') {
      stack.push({ indent, key })
      return
    }
    let value: SettingValue
    try {
      value = JSON.parse(m[2]) as SettingValue
    } catch {
      value = m[2].replace(/^['"]|['"]$/g, '')
    }
    flat[path] = value
  })
  return flat
}

export interface ImportPlan {
  apply: Record<string, SettingValue>
  same: string[]
  unknown: string[]
  wrongKind: string[]
  locked: string[]
  notActive: string[]
  notImportable: string[]
}

function fitsKind(item: SettingItem, v: SettingValue): boolean {
  if (v === null) return true
  switch (item.kind) {
    case 'toggle':
      return typeof v === 'boolean'
    case 'integer':
    case 'number':
      return typeof v === 'number' && Number.isFinite(v)
    case 'select':
      return !item.options?.length || item.options.some((o) => o.value === String(v))
    case 'list':
      return Array.isArray(v) && v.every((x) => typeof x === 'string')
    case 'map':
    case 'json':
      return typeof v === 'object'
    default:
      return typeof v === 'string'
  }
}

export function planImport(values: Record<string, SettingValue>, items: SettingItem[]): ImportPlan {
  const byKey = new Map(items.map((i) => [i.key, i]))
  const plan: ImportPlan = {
    apply: {},
    same: [],
    unknown: [],
    wrongKind: [],
    locked: [],
    notActive: [],
    notImportable: [],
  }
  for (const [key, value] of Object.entries(values)) {
    const item = byKey.get(key)
    if (!item) plan.unknown.push(key)
    else if (item.lockedReason) plan.locked.push(item.label)
    else if (item.inactive) plan.notActive.push(item.label)
    else if (item.kind === 'secret' || item.kind === 'readonly') plan.notImportable.push(item.label)
    else if (!fitsKind(item, value))
      plan.wrongKind.push(`${item.label} (got ${JSON.stringify(value)})`)
    else if (JSON.stringify(value) === JSON.stringify(item.value)) plan.same.push(item.label)
    else plan.apply[key] = value
  }
  return plan
}
