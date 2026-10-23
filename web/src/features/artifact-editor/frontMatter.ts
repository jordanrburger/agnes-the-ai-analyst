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
  return trimmed.replace(/^(['"])(.*)\1$/, '$2')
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

export function withMode(frontMatter: string, mode: EditorMode): string | null {
  if (!understood(frontMatter)) return null
  if (detectMode(frontMatter) === mode) return frontMatter
  if (frontMatter.trim() === '') return mode === 'slides' ? SLIDES_BLOCK : ''
  if (frontMatter === SLIDES_BLOCK) return ''
  const found = parts(frontMatter)
  if (!found) return null
  const { open, lines, close, tail, eol } = found
  const at = lines.findIndex((line) => AGNES_KEY.test(line))
  const next = [...lines]
  if (at < 0) {
    next.push('agnes:', `  mode: ${mode}`)
  } else {
    const rest = agnesRest(lines[at] ?? '')
    if (rest) {
      const pairs = flowPairs(rest)
      if (!pairs) return null
      const index = pairs.findIndex((candidate) => pairKey(candidate) === 'mode')
      if (index >= 0) pairs[index] = `mode: ${mode}`
      else pairs.push(`mode: ${mode}`)
      next[at] = `agnes: {${pairs.join(', ')}}`
    } else {
      const block = blockOf(lines, at)
      if (!block) return null
      if (block.modeAt >= 0) next[block.modeAt] = `${block.indent}mode: ${mode}`
      else next.splice(at + 1, 0, `${block.indent}mode: ${mode}`)
    }
  }
  const rebuilt = open + next.join(eol) + close + tail
  return detectMode(rebuilt) === mode ? rebuilt : null
}
