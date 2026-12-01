export interface EnvRow {
  name: string
  value: string
}

export function parseEnv(raw: string | null | undefined): EnvRow[] {
  if (!raw) return []
  try {
    const obj: unknown = JSON.parse(raw)
    if (!obj || typeof obj !== 'object') return []
    return Object.entries(obj as Record<string, unknown>).map(([name, value]) => ({
      name,
      value: typeof value === 'string' ? value : String(value),
    }))
  } catch {
    return []
  }
}
