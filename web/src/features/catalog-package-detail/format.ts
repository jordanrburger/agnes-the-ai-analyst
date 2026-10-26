export function latestSync(tables: { last_sync?: string | null }[]): string | null {
  let latest: string | null = null
  let latestMs = -Infinity
  for (const t of tables) {
    const ms = t.last_sync ? Date.parse(t.last_sync) : NaN
    if (!Number.isNaN(ms) && ms > latestMs) {
      latestMs = ms
      latest = t.last_sync ?? null
    }
  }
  return latest
}

export function queryModes(tables: { query_mode: string }[]): string[] {
  const modes = new Set(tables.map((t) => t.query_mode).filter(Boolean))
  return [...modes].sort()
}

export function tableLabel(table: { name: string; display_name?: string | null }): string {
  return table.display_name || table.name
}
