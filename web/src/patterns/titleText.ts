export const TITLE_ACRONYMS = new Set([
  'ai',
  'api',
  'arr',
  'bi',
  'crm',
  'csv',
  'kpi',
  'mrr',
  'nps',
  'nrr',
  'pdf',
  'q1',
  'q2',
  'q3',
  'q4',
  'roi',
  'sql',
  'ui',
  'url',
])

export function keepAcronyms(text: string): string {
  return text.replace(/[A-Za-z][A-Za-z0-9]*/g, (word) => {
    if (
      word !== word.toLowerCase() &&
      word !== word[0]!.toUpperCase() + word.slice(1).toLowerCase()
    )
      return word
    return TITLE_ACRONYMS.has(word.toLowerCase()) ? word.toUpperCase() : word
  })
}
