export function copyText(value: string): Promise<void> {
  const clipboard = typeof navigator !== 'undefined' ? navigator.clipboard : undefined
  if (!clipboard) return Promise.reject(new Error('Clipboard unavailable'))
  return clipboard.writeText(value)
}
