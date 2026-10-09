export const QUICK_FILTER_THRESHOLD = 6

export function foldText(text: string): string {
  return text
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
}

export function matchesAllTerms(haystack: string | string[], term: string): boolean {
  const terms = foldText(term).split(/\s+/).filter(Boolean)
  if (terms.length === 0) return true
  const folded = foldText(Array.isArray(haystack) ? haystack.join(' ') : haystack)
  return terms.every((t) => folded.includes(t))
}
