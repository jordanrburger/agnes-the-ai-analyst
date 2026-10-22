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

export function detectMode(frontMatter: string): EditorMode {
  const found = parts(frontMatter)
  if (!found) return 'document'
  const { lines } = found
  const at = lines.findIndex((line) => /^agnes[ \t]*:/.test(line))
  if (at < 0) return 'document'
  const rest = (lines[at] ?? '').replace(/^agnes[ \t]*:/, '').trim()
  if (rest) {
    const flow = /^\{\s*mode\s*:\s*([^,}]*?)\s*(?:,[^}]*)?\}$/.exec(rest)
    return flow && unquote(flow[1] ?? '') === 'slides' ? 'slides' : 'document'
  }
  for (let i = at + 1; i < lines.length; i += 1) {
    const line = lines[i] ?? ''
    if (line.trim() === '') continue
    if (!/^[ \t]/.test(line)) break
    const child = /^[ \t]+mode[ \t]*:(.*)$/.exec(line)
    if (child) return unquote(child[1] ?? '') === 'slides' ? 'slides' : 'document'
  }
  return 'document'
}

function understood(frontMatter: string): boolean {
  const found = parts(frontMatter)
  if (!found) return true
  const line = found.lines.find((candidate) => /^agnes[ \t]*:/.test(candidate))
  if (line === undefined) return true
  const rest = line.replace(/^agnes[ \t]*:/, '').trim()
  return rest === '' || /^\{\s*mode\s*:[^,}]*\}$/.test(rest)
}

export function withMode(frontMatter: string, mode: EditorMode): string | null {
  if (!understood(frontMatter)) return null
  if (detectMode(frontMatter) === mode) return frontMatter
  if (frontMatter.trim() === '') return mode === 'slides' ? SLIDES_BLOCK : ''
  if (frontMatter === SLIDES_BLOCK) return ''
  const found = parts(frontMatter)
  if (!found) return null
  const { open, lines, close, tail, eol } = found
  const at = lines.findIndex((line) => /^agnes[ \t]*:/.test(line))
  const next = [...lines]
  if (at < 0) {
    next.push('agnes:', `  mode: ${mode}`)
  } else {
    const rest = (lines[at] ?? '').replace(/^agnes[ \t]*:/, '').trim()
    if (rest) {
      if (!/^\{\s*mode\s*:[^,}]*\}$/.test(rest)) return null
      next[at] = `agnes: {mode: ${mode}}`
    } else {
      let modeAt = -1
      let indent = '  '
      for (let i = at + 1; i < lines.length; i += 1) {
        const line = lines[i] ?? ''
        if (line.trim() === '') continue
        if (!/^[ \t]/.test(line)) break
        indent = /^[ \t]+/.exec(line)?.[0] ?? indent
        if (modeAt < 0 && /^[ \t]+mode[ \t]*:/.test(line)) modeAt = i
      }
      if (modeAt >= 0) {
        const lead = /^[ \t]+/.exec(lines[modeAt] ?? '')?.[0] ?? indent
        next[modeAt] = `${lead}mode: ${mode}`
      } else {
        next.splice(at + 1, 0, `${indent}mode: ${mode}`)
      }
    }
  }
  const rebuilt = open + next.join(eol) + close + tail
  return detectMode(rebuilt) === mode ? rebuilt : null
}
