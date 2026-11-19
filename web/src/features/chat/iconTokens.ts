const FENCE_LINE = /^ {0,3}(`{3,}|~{3,})/
const UNCLOSED_ICON = /`icon:([a-z][a-z0-9-]*)(\*\*|__)?([ \t]*)(?=[^`a-z0-9-])/g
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

const repairLine = (line: string): string =>
  line.replace(
    UNCLOSED_ICON,
    (whole: string, name: string, strong: string | undefined, space: string, at: number) => {
      const token = `\`icon:${name}\``
      const rest = line.slice(at + whole.length)
      if (strong && rest.includes(strong)) return `${token} ${strong}`
      return strong || space ? `${token} ` : token
    },
  )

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
