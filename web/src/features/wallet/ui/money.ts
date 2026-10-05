export function money(usd: string | null | undefined): string {
  if (usd === null || usd === undefined || usd.trim() === '') return 'Unknown'
  const value = usd.trim()
  return value.startsWith('-') ? `-$${value.slice(1)}` : `$${value}`
}
