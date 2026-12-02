export interface SetSearch {
  run?: string
  show?: 'problems' | 'changed'
  attempt?: string
  question?: string
  runs?: '1'
}

const text = (value: unknown): string | undefined =>
  typeof value === 'string' && value !== '' ? value : undefined

export function validateSetSearch(raw: Record<string, unknown>): SetSearch {
  const out: SetSearch = {}
  const run = text(raw.run)
  if (run) out.run = run
  if (raw.show === 'problems' || raw.show === 'changed') out.show = raw.show
  const attempt = text(raw.attempt)
  const question = text(raw.question)
  if (attempt) out.attempt = attempt
  else if (question) out.question = question
  else if (String(raw.runs) === '1') out.runs = '1'
  return out
}
