const FENCE_LINE = /^ {0,3}(`{3,}|~{3,})/
const BLOCK_START = /^ {0,3}</
const SVG_ROOT = /^<svg[\s/>]/i
const SVG_END_TAG = /<\/svg[\s/>]/iy
const SVG_CLOSE = /<\/svg\s*>/iy
const COMMENT_END = /--!?>/g
const BACKTICK_RUN = /`+/g

const skipMarkup = (text: string, lt: number): number | null => {
  if (text.startsWith('<!--', lt)) {
    const body = lt + 4
    if (text.startsWith('>', body)) return body + 1
    if (text.startsWith('->', body)) return body + 2
    COMMENT_END.lastIndex = body
    const end = COMMENT_END.exec(text)
    return end ? end.index + end[0].length : -1
  }
  if (text.startsWith('<![CDATA[', lt)) {
    const end = text.indexOf(']]>', lt + 9)
    return end < 0 ? -1 : end + 3
  }
  if (text.startsWith('<!', lt) || text.startsWith('<?', lt)) {
    const end = text.indexOf('>', lt + 2)
    return end < 0 ? -1 : end + 1
  }
  return null
}

const svgEndTagEnd = (text: string, from: number): number => {
  let at = from
  for (;;) {
    const lt = text.indexOf('<', at)
    if (lt < 0) return -1
    const skipped = skipMarkup(text, lt)
    if (skipped === -1) return -1
    if (skipped !== null) {
      at = skipped
      continue
    }
    SVG_END_TAG.lastIndex = lt
    if (SVG_END_TAG.test(text)) {
      SVG_CLOSE.lastIndex = lt
      return SVG_CLOSE.test(text) ? SVG_CLOSE.lastIndex : -1
    }
    at = lt + 1
  }
}

const skipWhitespace = (text: string, from: number): number => {
  let at = from
  while (at < text.length && /\s/.test(text.charAt(at))) at++
  return at
}

const svgRootAt = (text: string, from: number): number => {
  let at = from
  for (;;) {
    at = skipWhitespace(text, at)
    const skipped = skipMarkup(text, at)
    if (skipped === null) return SVG_ROOT.test(text.slice(at, at + 5)) ? at : -1
    if (skipped === -1) return -1
    at = skipped
  }
}

const lineAt = (text: string, from: number): string => {
  const end = text.indexOf('\n', from)
  return end < 0 ? text.slice(from) : text.slice(from, end)
}

const endsBlock = (text: string, at: number): boolean => {
  if (lineAt(text, at).trim() !== '') return false
  const lineEnd = text.indexOf('\n', at)
  return lineEnd < 0 || lineAt(text, lineEnd + 1).trim() === ''
}

const standaloneSvgEnd = (text: string, start: number): number => {
  const root = svgRootAt(text, start)
  if (root < 0) return -1
  const end = svgEndTagEnd(text, root)
  return end >= 0 && endsBlock(text, end) ? end : -1
}

const fenceFor = (body: string): string => {
  const longest = Math.max(0, ...Array.from(body.matchAll(BACKTICK_RUN), (run) => run[0].length))
  return '`'.repeat(Math.max(3, longest + 1))
}

const asSvgFence = (body: string): string => {
  const fence = fenceFor(body)
  return `${fence}svg\n${body}\n${fence}`
}

const closesFence = (line: string, marker: string): boolean => {
  const match = FENCE_LINE.exec(line)
  return (
    !!match?.[1] &&
    match[1][0] === marker[0] &&
    match[1].length >= marker.length &&
    line.slice(match[0].length).trim() === ''
  )
}

export const fenceRawSvg = (markdown: string): string => {
  let out = ''
  let pos = 0
  let openFence: string | null = null
  let blockStart = true
  while (pos < markdown.length) {
    const line = lineAt(markdown, pos)
    if (openFence !== null) {
      if (closesFence(line, openFence)) openFence = null
    } else {
      const fence = FENCE_LINE.exec(line)?.[1]
      if (fence) {
        openFence = fence
      } else if (blockStart && BLOCK_START.test(line)) {
        const end = standaloneSvgEnd(markdown, pos)
        if (end >= 0) {
          out += asSvgFence(markdown.slice(pos, end).trim())
          pos = end
          blockStart = false
          continue
        }
      }
    }
    blockStart = openFence === null && line.trim() === ''
    out += markdown.slice(pos, pos + line.length + 1)
    pos += line.length + 1
  }
  return out
}
