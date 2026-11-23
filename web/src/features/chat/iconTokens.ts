const FENCE_LINE = /^ {0,3}(`{3,}|~{3,})/
const UNCLOSED_ICON = /^`icon:([a-z][a-z0-9-]*)(\*\*|__)?([ \t]*)(?=[^`a-z0-9-])/
const MARKER = '`icon:'

const closesFence = (line: string, marker: string): boolean => {
  const match = FENCE_LINE.exec(line)
  return (
    !!match?.[1] &&
    match[1][0] === marker[0] &&
    match[1].length >= marker.length &&
    line.slice(match[0].length).trim() === ''
  )
}

const runLength = (line: string, at: number): number => {
  let end = at
  while (line[end] === '`') end += 1
  return end - at
}

const closingRun = (line: string, from: number, size: number): number => {
  let at = line.indexOf('`', from)
  while (at !== -1) {
    const length = runLength(line, at)
    if (length === size) return at
    at = line.indexOf('`', at + length)
  }
  return -1
}

const repairedOpening = (line: string, at: number): { text: string; length: number } | null => {
  const match = UNCLOSED_ICON.exec(line.slice(at))
  if (!match) return null
  const [whole, name, strong, space] = match
  const token = `\`icon:${name}\``
  const rest = line.slice(at + whole.length)
  if (strong && rest.includes(strong)) return { text: `${token} ${strong}`, length: whole.length }
  return { text: strong || space ? `${token} ` : token, length: whole.length }
}

const repairLine = (line: string): string => {
  let out = ''
  let at = 0
  while (at < line.length) {
    const tick = line.indexOf('`', at)
    if (tick === -1) return out + line.slice(at)
    out += line.slice(at, tick)
    const size = runLength(line, tick)
    const close = closingRun(line, tick + size, size)
    if (close !== -1) {
      out += line.slice(tick, close + size)
      at = close + size
      continue
    }
    const repaired = size === 1 ? repairedOpening(line, tick) : null
    if (repaired) {
      out += repaired.text
      at = tick + repaired.length
      continue
    }
    out += line.slice(tick, tick + size)
    at = tick + size
  }
  return out
}

export const repairIconTokens = (markdown: string): string => {
  if (!markdown.includes(MARKER)) return markdown
  let openFence: string | null = null
  return markdown
    .split('\n')
    .map((line) => {
      if (openFence !== null) {
        if (closesFence(line, openFence)) openFence = null
        return line
      }
      const fence = FENCE_LINE.exec(line)?.[1]
      if (fence) {
        openFence = fence
        return line
      }
      return line.includes(MARKER) ? repairLine(line) : line
    })
    .join('\n')
}
