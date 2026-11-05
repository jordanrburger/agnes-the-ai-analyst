interface TreeRow {
  id: string
  title: string
  parent_page_id?: string | null
}

export const TREE_INDENT = 16

export function pageDepths(rows: readonly TreeRow[]): Map<string, number> {
  const parents = new Map(rows.map((row) => [row.id, row.parent_page_id ?? null]))
  const depths = new Map<string, number>()
  for (const row of rows) {
    let depth = 0
    let cursor = parents.get(row.id) ?? null
    const seen = new Set([row.id])
    while (cursor !== null && parents.has(cursor) && !seen.has(cursor)) {
      seen.add(cursor)
      depth += 1
      cursor = parents.get(cursor) ?? null
    }
    depths.set(row.id, depth)
  }
  return depths
}

export function descendantIds(rows: readonly TreeRow[], id: string): Set<string> {
  const found = new Set<string>([id])
  let grew = true
  while (grew) {
    grew = false
    for (const row of rows) {
      if (row.parent_page_id && found.has(row.parent_page_id) && !found.has(row.id)) {
        found.add(row.id)
        grew = true
      }
    }
  }
  return found
}

export function siblingsOf<T extends TreeRow>(
  rows: readonly T[],
  parentId: string | null,
  excluding: string,
): T[] {
  return rows.filter((row) => (row.parent_page_id ?? null) === parentId && row.id !== excluding)
}

export function positionItems(siblings: readonly TreeRow[]): { value: string; label: string }[] {
  return [
    { value: '0', label: 'First' },
    ...siblings.map((row, index) => ({ value: String(index + 1), label: `After ${row.title}` })),
  ]
}
