import type { ReactElement } from 'react'

export interface KindGlyphProps {
  kind: 'group' | 'connection'
}

// Ports the shape app/web/static/js/kind_glyph.js draws for client-side rows
// into JSX, so a React page needs no `innerHTML`. Only the kind(s) a page
// actually uses — that file's own header comment explains why `group` lives
// there at all: an audience, not a resource kind, drawn on as many pages as
// any kind is. Add another kind here only when a page needs it; this is not
// meant to become a second copy of the whole set. A bare, decorative shape
// (`aria-hidden`) — same as the legacy script's bare `AgnesKindGlyph.get()`
// string — so the caller's own wrapper carries the row's `role="img"` /
// label, exactly as the legacy `.apd-ava` div does.
function GroupShape() {
  return (
    <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path
        d="M16 20v-1.6a4 4 0 0 0-4-4H7a4 4 0 0 0-4 4V20"
        stroke="currentColor"
        strokeWidth={1.6}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <circle cx={9.5} cy={7.5} r={3.5} stroke="currentColor" strokeWidth={1.6} />
      <path
        d="M16.5 4.4a3.5 3.5 0 0 1 0 6.7M21 20v-1.6a4 4 0 0 0-3-3.87"
        stroke="currentColor"
        strokeWidth={1.6}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  )
}

function ConnectionShape() {
  return (
    <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path
        d="M10 14a4 4 0 0 0 5.66 0l3-3a4 4 0 0 0-5.66-5.66l-1 1"
        stroke="currentColor"
        strokeWidth={1.7}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <path
        d="M14 10a4 4 0 0 0-5.66 0l-3 3a4 4 0 0 0 5.66 5.66l1-1"
        stroke="currentColor"
        strokeWidth={1.7}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  )
}

const SHAPE: Record<KindGlyphProps['kind'], () => ReactElement> = {
  group: GroupShape,
  connection: ConnectionShape,
}

export function KindGlyph({ kind }: KindGlyphProps) {
  const Shape = SHAPE[kind]
  return <Shape />
}
