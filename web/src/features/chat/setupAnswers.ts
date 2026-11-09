const OPEN = /```setup_choices[ \t]*\r?\n/i
const ITEM = /^\s*[-*]\s+([a-z_]+):\s*(.+?)\s*$/

export interface SetupChoice {
  key: string
  label: string
}

export const SKIP_KEY = 's'

export const setupChoicesOf = (markdown: string): SetupChoice[] => {
  const open = OPEN.exec(markdown)
  if (!open) return []
  const bodyStart = open.index + open[0].length
  const close = markdown.indexOf('```', bodyStart)
  if (close === -1) return []
  return markdown
    .slice(bodyStart, close)
    .split('\n')
    .flatMap((line) => {
      const [, key, label] = ITEM.exec(line) ?? []
      return key && label ? [{ key, label }] : []
    })
}

export const setupAnswer = (choices: readonly SetupChoice[], index: number | null): string => {
  const picked = index === null ? choices[0] : choices[index]
  if (!picked) return ''
  const lead = index === null ? SKIP_KEY.toUpperCase() : `${index + 1}`
  return `${lead}: ${picked.label}`
}

export const choiceIndexOfKey = (key: string, count: number): number | null | undefined => {
  if (key.toLowerCase() === SKIP_KEY) return null
  const digit = Number(key)
  return Number.isInteger(digit) && digit >= 1 && digit <= count ? digit - 1 : undefined
}
