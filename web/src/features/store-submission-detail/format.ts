export function elapsedLabel(sinceIso: string | null | undefined, nowMs: number): string {
  if (!sinceIso) return '0s'
  const since = new Date(sinceIso).getTime()
  if (Number.isNaN(since)) return '0s'
  const sec = Math.max(0, Math.floor((nowMs - since) / 1000))
  if (sec < 60) return `${sec}s`
  return `${Math.floor(sec / 60)}m ${sec % 60}s`
}
