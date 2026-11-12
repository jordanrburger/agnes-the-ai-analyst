import type { ReactNode } from 'react'
import { TREE_INDENT } from './pageTree'

export function TreeIndent({ depth, children }: { depth: number; children: ReactNode }) {
  if (depth <= 0) return <>{children}</>
  return <div style={{ paddingInlineStart: depth * TREE_INDENT }}>{children}</div>
}
