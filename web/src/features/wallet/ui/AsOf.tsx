export function utcText(at: string): string | null {
  const date = new Date(at)
  if (Number.isNaN(date.getTime())) return null
  return `${date.toISOString().slice(0, 19).replace('T', ' ')} UTC`
}

export interface AsOfProps {
  at: string | null | undefined
  timezone?: 'UTC'
}

export function AsOf({ at }: AsOfProps) {
  const text = at ? utcText(at) : null
  if (!text) return <span className="tw:text-muted-foreground">As of: time unknown</span>
  return (
    <time className="tw:text-muted-foreground" dateTime={at ?? undefined}>
      As of {text}
    </time>
  )
}
