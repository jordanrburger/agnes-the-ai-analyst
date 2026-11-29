const READABLE_MIN_CHARS = 200

export function isReadableText(value: unknown): value is string {
  if (typeof value !== 'string' || value.trim() === '') return false
  return /[\n\r]/.test(value.trim()) || value.length > READABLE_MIN_CHARS
}

export function splitReadable<T>(args: Record<string, T>): {
  rest: Record<string, T>
  texts: [string, string][]
} {
  const rest: Record<string, T> = {}
  const texts: [string, string][] = []
  for (const [name, value] of Object.entries(args)) {
    if (isReadableText(value)) texts.push([name, value])
    else rest[name] = value
  }
  return { rest, texts }
}
