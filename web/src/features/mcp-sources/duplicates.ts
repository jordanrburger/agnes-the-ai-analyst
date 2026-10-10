import type { MCPSource } from './types'

export function duplicateNames(sources: readonly MCPSource[] | undefined): string[] {
  return (sources ?? []).filter((s) => s.possible_duplicate).map((s) => s.name || s.id)
}
