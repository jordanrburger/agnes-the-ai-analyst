import type { ReactElement } from 'react'

export type KindGlyphName =
  'group' | 'doc' | 'plugins' | 'memory' | 'agent' | 'flag' | 'bulb' | 'fallback'

export interface KindGlyphProps {
  kind: KindGlyphName
  size?: number
}

interface ShapeProps {
  size?: number
}

function GroupShape({ size }: ShapeProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden="true">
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

function DocShape({ size }: ShapeProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path d="M7 4h7l4 4v12H7z" stroke="currentColor" strokeWidth={1.6} strokeLinejoin="round" />
      <path d="M13 4v4h4" stroke="currentColor" strokeWidth={1.6} />
    </svg>
  )
}

function PluginsShape({ size }: ShapeProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path
        d="M10 4a2 2 0 1 1 4 0v2h3a1 1 0 0 1 1 1v3h2a2 2 0 1 1 0 4h-2v3a1 1 0 0 1-1 1h-3v-2a2 2 0 1 0-4 0v2H7a1 1 0 0 1-1-1v-3H4a2 2 0 1 1 0-4h2V7a1 1 0 0 1 1-1h3V4Z"
        stroke="currentColor"
        strokeWidth={1.6}
        strokeLinejoin="round"
      />
    </svg>
  )
}

function MemoryShape({ size }: ShapeProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden="true">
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
    </svg>
  )
}

function AgentShape({ size }: ShapeProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <rect x={4} y={8} width={16} height={11} rx={2.5} stroke="currentColor" strokeWidth={1.6} />
      <path
        d="M12 4v4M8.5 13h.01M15.5 13h.01"
        stroke="currentColor"
        strokeWidth={1.6}
        strokeLinecap="round"
      />
      <circle cx={12} cy={4} r={1.2} fill="currentColor" />
    </svg>
  )
}

function FlagShape({ size }: ShapeProps) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M5.5 21V4M5.5 4h11l-2.2 4 2.2 4h-11" />
    </svg>
  )
}

function BulbShape({ size }: ShapeProps) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M9 18h6M10 22h4M12 2a7 7 0 0 0-4 12.7c.6.5 1 1.3 1 2.1V17h6v-.2c0-.8.4-1.6 1-2.1A7 7 0 0 0 12 2z" />
    </svg>
  )
}

function FallbackShape({ size }: ShapeProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <rect x={4} y={4} width={16} height={16} rx={3} stroke="currentColor" strokeWidth={1.7} />
    </svg>
  )
}

const SHAPE: Record<KindGlyphName, (props: ShapeProps) => ReactElement> = {
  group: GroupShape,
  doc: DocShape,
  plugins: PluginsShape,
  memory: MemoryShape,
  agent: AgentShape,
  flag: FlagShape,
  bulb: BulbShape,
  fallback: FallbackShape,
}

export function KindGlyph({ kind, size }: KindGlyphProps) {
  const Shape = SHAPE[kind]
  return <Shape size={size} />
}
