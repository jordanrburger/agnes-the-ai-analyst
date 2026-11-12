export type Span = readonly [number, number]

export interface Blanks {
  text: string
  spans: Span[]
}

const BLANK = /\{\{([^{}]+)\}\}/g

export const resolveBlanks = (raw: string): Blanks | null => {
  let out = ''
  let last = 0
  const spans: Span[] = []
  for (const match of raw.matchAll(BLANK)) {
    const hint = (match[1] ?? '').trim()
    if (!hint) continue
    out += raw.slice(last, match.index)
    spans.push([out.length, out.length + hint.length])
    out += hint
    last = match.index + match[0].length
  }
  return spans.length ? { text: out + raw.slice(last), spans } : null
}
