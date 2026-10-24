export type EditorMode = 'document' | 'slides'

export interface SplitDocument {
  frontMatter: string
  body: string
}

const FRONT_MATTER = /^---[ \t]*\r?\n([\s\S]*?)\r?\n---[ \t]*(?:\r?\n|$)/
const PARTS = /^(---[ \t]*\r?\n)([\s\S]*?)(\r?\n---[ \t]*(?:\r?\n|$))([\s\S]*)$/
const LEADING_BLANK_LINES = /^(?:[ \t]*\r?\n)*/
const SLIDES_BLOCK = '---\nagnes:\n  mode: slides\n---\n\n'

export function splitFrontMatter(markdown: string): SplitDocument {
  const match = FRONT_MATTER.exec(markdown)
  if (!match) return { frontMatter: '', body: markdown.replace(LEADING_BLANK_LINES, '') }
  const rest = markdown.slice(match[0].length)
  const blank = LEADING_BLANK_LINES.exec(rest)?.[0] ?? ''
  return { frontMatter: match[0] + blank, body: rest.slice(blank.length) }
}

function unquote(value: string): string {
  const trimmed = value.replace(/\s+#.*$/, '').trim()
  if (/^"(?:[^"\\]|\\.)*"$/.test(trimmed)) {
    try {
      return JSON.parse(trimmed) as string
    } catch {
      return trimmed.slice(1, -1)
    }
  }
  if (/^'(?:[^']|'')*'$/.test(trimmed)) return trimmed.slice(1, -1).replace(/''/g, "'")
  return trimmed
}

function parts(frontMatter: string) {
  const match = PARTS.exec(frontMatter)
  if (!match) return null
  return {
    open: match[1] ?? '',
    lines: (match[2] ?? '').split(/\r?\n/),
    close: match[3] ?? '',
    tail: match[4] ?? '',
    eol: frontMatter.includes('\r\n') ? '\r\n' : '\n',
  }
}

const AGNES_KEY = /^agnes[ \t]*:/
const SERVER_HEADER_LIMIT = 4096
const QUOTED = /"(?:[^"\\\n]|\\.)*"|'(?:[^'\n]|'')*'/g
const ANCHOR_OR_ALIAS = /(?:^[ \t]*(?:-[ \t]+)*|:[ \t]+|[,[{][ \t]*)[&*][^\s,\]}]/

function readsAsPlainMapping(lines: string[]): boolean {
  if (lines.join('\n').length > SERVER_HEADER_LIMIT) return false
  return !lines.some((line) =>
    ANCHOR_OR_ALIAS.test(line.replace(QUOTED, '""').replace(/(?:^|[ \t])#.*$/, '')),
  )
}

function agnesRest(line: string): string {
  return line
    .replace(AGNES_KEY, '')
    .replace(/^[ \t]*#.*$/, '')
    .trim()
}

function flowPairs(rest: string): string[] | null {
  if (!rest.startsWith('{') || !rest.endsWith('}')) return null
  const inner = rest.slice(1, -1)
  const pairs: string[] = []
  let depth = 0
  let quote = ''
  let current = ''
  for (const char of inner) {
    if (quote) {
      if (char === quote) quote = ''
    } else if (char === '"' || char === "'") {
      quote = char
    } else if (char === '{' || char === '[') {
      depth += 1
    } else if (char === '}' || char === ']') {
      depth -= 1
      if (depth < 0) return null
    } else if (char === ',' && depth === 0) {
      pairs.push(current.trim())
      current = ''
      continue
    }
    current += char
  }
  if (depth !== 0 || quote) return null
  if (current.trim()) pairs.push(current.trim())
  return pairs
}

function pairKey(pair: string): string {
  const colon = pair.indexOf(':')
  return colon < 0 ? '' : unquote(pair.slice(0, colon))
}

function pairValue(pair: string): string {
  return unquote(pair.slice(pair.indexOf(':') + 1))
}

interface Block {
  indent: string
  modeAt: number
}

function blockOf(lines: string[], at: number): Block | null {
  let indent = ''
  let modeAt = -1
  for (let i = at + 1; i < lines.length; i += 1) {
    const line = lines[i] ?? ''
    if (line.trim() === '' || line.trim().startsWith('#')) continue
    const lead = /^[ \t]*/.exec(line)?.[0] ?? ''
    if (lead === '') break
    if (lead.includes('\t')) return null
    if (indent === '') indent = lead
    if (lead.length < indent.length) return null
    if (lead === indent && /^ +(?:mode|"mode"|'mode')[ \t]*:/.test(line)) modeAt = i
  }
  return { indent: indent || '  ', modeAt }
}

export function detectMode(frontMatter: string): EditorMode {
  const found = parts(frontMatter)
  if (!found) return 'document'
  const { lines } = found
  if (!readsAsPlainMapping(lines)) return 'document'
  const at = lines.findIndex((line) => AGNES_KEY.test(line))
  if (at < 0) return 'document'
  const rest = agnesRest(lines[at] ?? '')
  if (rest) {
    const pairs = flowPairs(rest)
    const pair = pairs?.find((candidate) => pairKey(candidate) === 'mode')
    return pair && pairValue(pair) === 'slides' ? 'slides' : 'document'
  }
  const block = blockOf(lines, at)
  if (!block || block.modeAt < 0) return 'document'
  return pairValue((lines[block.modeAt] ?? '').trim()) === 'slides' ? 'slides' : 'document'
}

function understood(frontMatter: string): boolean {
  const found = parts(frontMatter)
  if (!found) return true
  if (!readsAsPlainMapping(found.lines)) return false
  const at = found.lines.findIndex((line) => AGNES_KEY.test(line))
  if (at < 0) return true
  const rest = agnesRest(found.lines[at] ?? '')
  return rest ? flowPairs(rest) !== null : blockOf(found.lines, at) !== null
}

export type AgnesValue = string | Record<string, string> | null

export const YAML_NULL: Record<string, string> = Object.freeze({})

const ENTRY_KEY = /^[A-Za-z][A-Za-z0-9_-]*$/
const PLAIN_SCALAR = /^[A-Za-z0-9_][A-Za-z0-9 _.-]*$/
const RESERVED_SCALAR = /^(?:true|false|null|yes|no|on|off|~|[-+]?[0-9.]+)$/i

function isYamlNull(value: AgnesValue): boolean {
  return value === YAML_NULL
}

function scalarText(value: string): string {
  return PLAIN_SCALAR.test(value) && !value.endsWith(' ') && !RESERVED_SCALAR.test(value)
    ? value
    : JSON.stringify(value)
}

function validValue(value: AgnesValue): boolean {
  if (value === null || isYamlNull(value)) return true
  if (typeof value === 'string') return !/[\r\n]/.test(value)
  return Object.entries(value).every(([name, text]) => ENTRY_KEY.test(name) && !/[\r\n]/.test(text))
}

function flowEntry(key: string, value: Exclude<AgnesValue, null>): string {
  if (isYamlNull(value)) return `${key}: null`
  if (typeof value === 'string') return `${key}: ${scalarText(value)}`
  const inner = Object.entries(value).map(([name, text]) => `${name}: ${scalarText(text)}`)
  return `${key}: {${inner.join(', ')}}`
}

function blockEntry(key: string, value: Exclude<AgnesValue, null>, indent: string): string[] {
  if (isYamlNull(value)) return [`${indent}${key}: null`]
  if (typeof value === 'string') return [`${indent}${key}: ${scalarText(value)}`]
  const entries = Object.entries(value)
  if (entries.length === 0) return [`${indent}${key}: {}`]
  return [
    `${indent}${key}:`,
    ...entries.map(([name, text]) => `${indent}${indent}${name}: ${scalarText(text)}`),
  ]
}

function sameValue(a: AgnesValue, b: AgnesValue): boolean {
  if (isYamlNull(a)) return isYamlNull(b) || b === 'null'
  if (isYamlNull(b)) return a === 'null'
  if (a === null || b === null) return a === b
  if (typeof a === 'string' || typeof b === 'string') return a === b
  const left = Object.entries(a).sort(([x], [y]) => x.localeCompare(y))
  const right = Object.entries(b).sort(([x], [y]) => x.localeCompare(y))
  return JSON.stringify(left) === JSON.stringify(right)
}

function keyMatches(line: string, key: string): boolean {
  const colon = line.indexOf(':')
  return colon > 0 && unquote(line.slice(0, colon).trim()) === key
}

function leadOf(line: string): number {
  return (/^[ \t]*/.exec(line)?.[0] ?? '').length
}

function isBlank(line: string): boolean {
  return line.trim() === '' || line.trim().startsWith('#')
}

interface EntryRange {
  start: number
  end: number
}

function rangeOf(lines: string[], at: number, indent: string, key: string): EntryRange | null {
  for (let i = at + 1; i < lines.length; i += 1) {
    const line = lines[i] ?? ''
    if (isBlank(line)) continue
    const lead = leadOf(line)
    if (lead === 0) return null
    if (lead === indent.length && keyMatches(line, key)) {
      let end = i + 1
      for (let j = i + 1; j < lines.length; j += 1) {
        const next = lines[j] ?? ''
        if (isBlank(next)) continue
        if (leadOf(next) <= indent.length) break
        end = j + 1
      }
      return { start: i, end }
    }
  }
  return null
}

function hasChildren(lines: string[], at: number): boolean {
  for (let i = at + 1; i < lines.length; i += 1) {
    const line = lines[i] ?? ''
    if (isBlank(line)) continue
    return leadOf(line) > 0
  }
  return false
}

function flowRecord(text: string): Record<string, string> | null {
  const pairs = flowPairs(text)
  if (!pairs) return null
  const record: Record<string, string> = {}
  for (const pair of pairs) record[pairKey(pair)] = pairValue(pair)
  return record
}

export function readAgnesEntry(frontMatter: string, key: string): AgnesValue {
  const found = parts(frontMatter)
  if (!found || !understood(frontMatter)) return null
  const { lines } = found
  const at = lines.findIndex((line) => AGNES_KEY.test(line))
  if (at < 0) return null
  const rest = agnesRest(lines[at] ?? '')
  if (rest) {
    const pair = flowPairs(rest)?.find((candidate) => pairKey(candidate) === key)
    if (pair === undefined) return null
    const raw = pair.slice(pair.indexOf(':') + 1).trim()
    return raw.startsWith('{') ? flowRecord(raw) : unquote(raw)
  }
  const block = blockOf(lines, at)
  if (!block) return null
  const range = rangeOf(lines, at, block.indent, key)
  if (!range) return null
  const head = lines[range.start] ?? ''
  const inline = head.slice(head.indexOf(':') + 1).trim()
  if (range.end === range.start + 1) {
    return inline.startsWith('{') ? flowRecord(inline) : unquote(inline)
  }
  const record: Record<string, string> = {}
  let childLead = -1
  for (let i = range.start + 1; i < range.end; i += 1) {
    const line = lines[i] ?? ''
    if (isBlank(line)) continue
    if (childLead < 0) childLead = leadOf(line)
    if (leadOf(line) !== childLead) continue
    record[pairKey(line.trim())] = pairValue(line.trim())
  }
  return record
}

export type AgnesRaw = { raw: string } | { nested: true } | null

function rawScalar(text: string): string {
  return text.replace(/\s+#.*$/, '').trim()
}

export function readAgnesRaw(frontMatter: string, key: string): AgnesRaw {
  const found = parts(frontMatter)
  if (!found || !understood(frontMatter)) return null
  const { lines } = found
  const at = lines.findIndex((line) => AGNES_KEY.test(line))
  if (at < 0) return null
  const rest = agnesRest(lines[at] ?? '')
  if (rest) {
    const pair = flowPairs(rest)?.find((candidate) => pairKey(candidate) === key)
    return pair === undefined ? null : { raw: rawScalar(pair.slice(pair.indexOf(':') + 1)) }
  }
  const block = blockOf(lines, at)
  if (!block) return null
  const range = rangeOf(lines, at, block.indent, key)
  if (!range) return null
  if (range.end !== range.start + 1) return { nested: true }
  const head = lines[range.start] ?? ''
  return { raw: rawScalar(head.slice(head.indexOf(':') + 1)) }
}

function removeEntry(frontMatter: string, key: string): string | null {
  if (readAgnesEntry(frontMatter, key) === null) return frontMatter
  const found = parts(frontMatter)
  if (!found) return null
  const { open, lines, close, tail, eol } = found
  const at = lines.findIndex((line) => AGNES_KEY.test(line))
  if (at < 0) return frontMatter
  const next = [...lines]
  const rest = agnesRest(lines[at] ?? '')
  if (rest) {
    const pairs = flowPairs(rest)
    if (!pairs) return null
    const kept = pairs.filter((candidate) => pairKey(candidate) !== key)
    if (kept.length === 0) next.splice(at, 1)
    else next[at] = `agnes: {${kept.join(', ')}}`
  } else {
    const block = blockOf(lines, at)
    if (!block) return null
    const range = rangeOf(lines, at, block.indent, key)
    if (!range) return frontMatter
    next.splice(range.start, range.end - range.start)
    if (!hasChildren(next, at)) next.splice(at, 1)
  }
  if (next.every((line) => line.trim() === '')) return ''
  const rebuilt = open + next.join(eol) + close + tail
  return understood(rebuilt) && readAgnesEntry(rebuilt, key) === null ? rebuilt : null
}

export function setAgnesEntry(frontMatter: string, key: string, value: AgnesValue): string | null {
  if (!ENTRY_KEY.test(key) || !validValue(value)) return null
  if (!understood(frontMatter)) return null
  if (value === null) return removeEntry(frontMatter, key)
  if (isYamlNull(value)) {
    const raw = readAgnesRaw(frontMatter, key)
    if (raw !== null && 'raw' in raw && /^(?:null|~|)$/.test(raw.raw)) return frontMatter
  } else if (sameValue(readAgnesEntry(frontMatter, key), value)) return frontMatter
  if (frontMatter.trim() === '') {
    return `---\nagnes:\n${blockEntry(key, value, '  ').join('\n')}\n---\n\n`
  }
  const found = parts(frontMatter)
  if (!found) return null
  const { open, lines, close, tail, eol } = found
  const at = lines.findIndex((line) => AGNES_KEY.test(line))
  const next = [...lines]
  if (at < 0) {
    next.push('agnes:', ...blockEntry(key, value, '  '))
  } else {
    const rest = agnesRest(lines[at] ?? '')
    if (rest) {
      const pairs = flowPairs(rest)
      if (!pairs) return null
      const index = pairs.findIndex((candidate) => pairKey(candidate) === key)
      if (index >= 0) pairs[index] = flowEntry(key, value)
      else pairs.push(flowEntry(key, value))
      next[at] = `agnes: {${pairs.join(', ')}}`
    } else {
      const block = blockOf(lines, at)
      if (!block) return null
      const range = rangeOf(lines, at, block.indent, key)
      const written = blockEntry(key, value, block.indent)
      if (range) next.splice(range.start, range.end - range.start, ...written)
      else next.splice(at + 1, 0, ...written)
    }
  }
  const rebuilt = open + next.join(eol) + close + tail
  if (!understood(rebuilt) || !sameValue(readAgnesEntry(rebuilt, key), value)) return null
  return rebuilt
}

export function withMode(frontMatter: string, mode: EditorMode): string | null {
  if (!understood(frontMatter)) return null
  if (detectMode(frontMatter) === mode) return frontMatter
  if (frontMatter === SLIDES_BLOCK) return ''
  const rebuilt = setAgnesEntry(frontMatter, 'mode', mode)
  return rebuilt !== null && detectMode(rebuilt) === mode ? rebuilt : null
}
