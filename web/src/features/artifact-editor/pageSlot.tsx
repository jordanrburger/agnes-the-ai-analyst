import type { AnyExtension } from '@tiptap/core'
import type { CSSProperties, ReactNode } from 'react'
import type { EditorSlotContext } from './slots'

export function PageButton(_props: { context: EditorSlotContext }): ReactNode {
  return null
}

export function pageExtensions(): AnyExtension[] {
  return []
}

export function surfaceStyle(_frontMatter: string): CSSProperties {
  return { position: 'relative', maxWidth: 760, margin: '0 auto', padding: '24px 16px 96px' }
}

export function contentStyle(_frontMatter: string): CSSProperties {
  return { fontSize: '1rem' }
}
