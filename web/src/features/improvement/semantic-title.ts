const ATTRIBUTE_WORDS: Record<string, string> = {
  description: 'description',
  ai_context: 'note for the AI',
  definition: 'definition',
}

const OP_WORDS: Record<string, string> = {
  replace_text: 'Replace the text',
  append_caveat: 'Add a caveat',
}

const PROBE_WORDS: Record<string, string> = {
  supports: 'The data supports it',
  not_runnable: "Can't be tested on data",
}

const PROBE_REASON_WORDS: Record<string, string> = {
  no_probe_runner: 'no data test is set up for it',
}

const spaced = (code: string): string => code.replace(/[_-]+/g, ' ').trim()

const sentence = (code: string): string => {
  const text = spaced(code)
  return `${text.charAt(0).toUpperCase()}${text.slice(1)}`
}

const decoded = (raw: string): string => {
  try {
    return decodeURIComponent(raw)
  } catch {
    return raw
  }
}

const segmentName = (part: string): string | null => {
  const [kind, ...rest] = part.split(':')
  const name = decoded(rest.join(':'))
  if (!name) return null
  return kind === 'glossary' ? `Glossary term ${name}` : sentence(name)
}

export function semanticTitle(address: string): string | null {
  const hash = address.lastIndexOf('#')
  if (hash < 1) return null
  const model = address.slice(0, hash).split('/').at(-1) ?? ''
  const parts = address.slice(hash + 1).split('/')
  const attribute = parts.pop()
  if (!attribute) return null
  const names = parts.map(segmentName).filter((name): name is string => name !== null)
  const subject = names.length > 0 ? names.join(' › ') : `${sentence(model)} model`
  return `${subject} · ${ATTRIBUTE_WORDS[attribute] ?? spaced(attribute)}`
}

export const semanticOpText = (op: string): string => OP_WORDS[op] ?? sentence(op)

export const semanticProbeText = (verdict: string, reason: string | null): string => {
  const what = verdict ? (PROBE_WORDS[verdict] ?? sentence(verdict)) : ''
  const why = reason ? (PROBE_REASON_WORDS[reason] ?? spaced(reason)) : ''
  return [what, why].filter(Boolean).join(': ')
}
