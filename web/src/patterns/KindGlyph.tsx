import type { ReactElement, ReactNode } from 'react'

export interface KindGlyphProps {
  kind: 'group' | 'agent' | 'data' | 'library' | 'memory' | 'skill'
}

// Ports the shapes app/web/static/js/kind_glyph.js draws for client-side rows
// into JSX, so a React page needs no `innerHTML`. Only the kinds a page
// actually uses — that file's own header comment explains why `group` lives
// there at all: an audience, not a resource kind, drawn on as many pages as
// any kind is. The resource kinds here (agent, data, library, memory, skill)
// are keyed by their `--ds-kind-*` token name, exactly as in that file, so a
// caller that resolved a kind to its colour has resolved it to its glyph.
// Add another kind here only when a page needs it; this is not meant to
// become a second copy of the whole set. A bare, decorative shape
// (`aria-hidden`) — same as the legacy script's bare `AgnesKindGlyph.get()`
// string — so the caller's own wrapper carries the row's `role="img"` /
// label, exactly as the legacy `.apd-ava` div does.
function Shape({ children }: { children: ReactNode }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
      {children}
    </svg>
  )
}

function GroupShape() {
  return (
    <Shape>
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
    </Shape>
  )
}

// The running agent (the robot), not the agent TEMPLATE sheet.
function AgentShape() {
  return (
    <Shape>
      <rect x={4} y={8} width={16} height={11} rx={2.5} stroke="currentColor" strokeWidth={1.6} />
      <path
        d="M12 4v4M8.5 13h.01M15.5 13h.01"
        stroke="currentColor"
        strokeWidth={1.6}
        strokeLinecap="round"
      />
      <circle cx={12} cy={4} r={1.2} fill="currentColor" />
    </Shape>
  )
}

function DataShape() {
  return (
    <Shape>
      <ellipse cx={12} cy={6} rx={7} ry={3} stroke="currentColor" strokeWidth={1.7} />
      <path d="M5 6v6c0 1.66 3.13 3 7 3s7-1.34 7-3V6" stroke="currentColor" strokeWidth={1.7} />
      <path d="M5 12v6c0 1.66 3.13 3 7 3s7-1.34 7-3v-6" stroke="currentColor" strokeWidth={1.7} />
    </Shape>
  )
}

function LibraryShape() {
  return (
    <Shape>
      <path
        d="M9 7h6l4 4v9a1 1 0 0 1-1 1H9a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1Z"
        stroke="currentColor"
        strokeWidth={1.6}
        strokeLinejoin="round"
      />
      <path d="M15 7v4h4" stroke="currentColor" strokeWidth={1.6} />
      <path
        d="M6 16H5a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1h6l1 1"
        stroke="currentColor"
        strokeWidth={1.6}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </Shape>
  )
}

function MemoryShape() {
  return (
    <Shape>
      <rect
        x={4.5}
        y={3.5}
        width={15}
        height={17}
        rx={2.5}
        stroke="currentColor"
        strokeWidth={1.6}
      />
      <path
        d="M9.9 3.5v8.5l2.1-1.8 2.1 1.8v-8.5"
        stroke="currentColor"
        strokeWidth={1.6}
        strokeLinejoin="round"
      />
    </Shape>
  )
}

function SkillShape() {
  return (
    <Shape>
      <path
        d="M13 3 4 14h6l-1 7 9-11h-6l1-7Z"
        stroke="currentColor"
        strokeWidth={1.6}
        strokeLinejoin="round"
      />
    </Shape>
  )
}

const SHAPE: Record<KindGlyphProps['kind'], () => ReactElement> = {
  group: GroupShape,
  agent: AgentShape,
  data: DataShape,
  library: LibraryShape,
  memory: MemoryShape,
  skill: SkillShape,
}

export function KindGlyph({ kind }: KindGlyphProps) {
  const Shape = SHAPE[kind]
  return <Shape />
}
