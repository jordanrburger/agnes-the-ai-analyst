import type { ReactElement, ReactNode } from 'react'

export type KindGlyphName =
  | 'group'
  | 'doc'
  | 'plugins'
  | 'memory'
  | 'agent'
  | 'data'
  | 'library'
  | 'recipe'
  | 'skill'
  | 'table'
  | 'connection'
  | 'app'
  | 'collection'
  | 'metric'
  | 'flag'
  | 'bulb'
  | 'fallback'

export interface KindGlyphProps {
  kind: KindGlyphName
  size?: number
}

interface ShapeProps {
  size?: number
}

function Shape({ size, children }: ShapeProps & { children: ReactNode }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      {children}
    </svg>
  )
}

function Stroked({ size, children }: ShapeProps & { children: ReactNode }) {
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
      {children}
    </svg>
  )
}

function GroupShape({ size }: ShapeProps) {
  return (
    <Shape size={size}>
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

function DocShape({ size }: ShapeProps) {
  return (
    <Shape size={size}>
      <path d="M7 4h7l4 4v12H7z" stroke="currentColor" strokeWidth={1.6} strokeLinejoin="round" />
      <path d="M13 4v4h4" stroke="currentColor" strokeWidth={1.6} />
    </Shape>
  )
}

function PluginsShape({ size }: ShapeProps) {
  return (
    <Shape size={size}>
      <path
        d="M10 4a2 2 0 1 1 4 0v2h3a1 1 0 0 1 1 1v3h2a2 2 0 1 1 0 4h-2v3a1 1 0 0 1-1 1h-3v-2a2 2 0 1 0-4 0v2H7a1 1 0 0 1-1-1v-3H4a2 2 0 1 1 0-4h2V7a1 1 0 0 1 1-1h3V4Z"
        stroke="currentColor"
        strokeWidth={1.6}
        strokeLinejoin="round"
      />
    </Shape>
  )
}

function MemoryShape({ size }: ShapeProps) {
  return (
    <Shape size={size}>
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

function AgentShape({ size }: ShapeProps) {
  return (
    <Shape size={size}>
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

function DataShape({ size }: ShapeProps) {
  return (
    <Shape size={size}>
      <ellipse cx={12} cy={6} rx={7} ry={3} stroke="currentColor" strokeWidth={1.7} />
      <path d="M5 6v6c0 1.66 3.13 3 7 3s7-1.34 7-3V6" stroke="currentColor" strokeWidth={1.7} />
      <path d="M5 12v6c0 1.66 3.13 3 7 3s7-1.34 7-3v-6" stroke="currentColor" strokeWidth={1.7} />
    </Shape>
  )
}

function LibraryShape({ size }: ShapeProps) {
  return (
    <Shape size={size}>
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

function RecipeShape({ size }: ShapeProps) {
  return (
    <Shape size={size}>
      <path
        d="M6 3h9l4 4v14a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1Z"
        stroke="currentColor"
        strokeWidth={1.6}
        strokeLinejoin="round"
      />
      <path
        d="M14 3v4h4M8.5 12h7M8.5 16h7"
        stroke="currentColor"
        strokeWidth={1.6}
        strokeLinecap="round"
      />
    </Shape>
  )
}

function TableShape({ size }: ShapeProps) {
  return (
    <Shape size={size}>
      <rect x={3.5} y={4.5} width={17} height={15} rx={2} stroke="currentColor" strokeWidth={1.6} />
      <path d="M3.5 9.5h17M3.5 14.5h17M9.5 9.5v10" stroke="currentColor" strokeWidth={1.6} />
    </Shape>
  )
}

function SkillShape({ size }: ShapeProps) {
  return (
    <Shape size={size}>
      <path
        d="M13 3 4 14h6l-1 7 9-11h-6l1-7Z"
        stroke="currentColor"
        strokeWidth={1.6}
        strokeLinejoin="round"
      />
    </Shape>
  )
}

function ConnectionShape({ size }: ShapeProps) {
  return (
    <Shape size={size}>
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
    </Shape>
  )
}

function AppShape({ size }: ShapeProps) {
  return (
    <Shape size={size}>
      <rect
        x={3.5}
        y={4.5}
        width={17}
        height={15}
        rx={2.5}
        stroke="currentColor"
        strokeWidth={1.6}
      />
      <path d="M3.5 9h17" stroke="currentColor" strokeWidth={1.6} />
      <circle cx={6.6} cy={6.8} r={0.9} fill="currentColor" />
    </Shape>
  )
}

function CollectionShape({ size }: ShapeProps) {
  return (
    <Shape size={size}>
      <path
        d="M4 7.5A1.5 1.5 0 0 1 5.5 6h3.2a1.5 1.5 0 0 1 1.06.44L11 7.5h7.5A1.5 1.5 0 0 1 20 9v8.5a1.5 1.5 0 0 1-1.5 1.5h-13A1.5 1.5 0 0 1 4 17.5Z"
        stroke="currentColor"
        strokeWidth={1.6}
        strokeLinejoin="round"
      />
      <path d="M4 10.5h16" stroke="currentColor" strokeWidth={1.6} />
    </Shape>
  )
}

function MetricShape({ size }: ShapeProps) {
  return (
    <Shape size={size}>
      <path
        d="M12 7.2C10.4 5.7 7.9 5.1 4 5.6v12.6c3.9-.5 6.4.1 8 1.6 1.6-1.5 4.1-2.1 8-1.6V5.6c-3.9-.5-6.4.1-8 1.6Z"
        stroke="currentColor"
        strokeWidth={1.6}
        strokeLinejoin="round"
      />
      <path d="M12 7.2v12.6" stroke="currentColor" strokeWidth={1.6} />
    </Shape>
  )
}

function FlagShape({ size }: ShapeProps) {
  return (
    <Stroked size={size}>
      <path d="M5.5 21V4M5.5 4h11l-2.2 4 2.2 4h-11" />
    </Stroked>
  )
}

function BulbShape({ size }: ShapeProps) {
  return (
    <Stroked size={size}>
      <path d="M9 18h6M10 22h4M12 2a7 7 0 0 0-4 12.7c.6.5 1 1.3 1 2.1V17h6v-.2c0-.8.4-1.6 1-2.1A7 7 0 0 0 12 2z" />
    </Stroked>
  )
}

function FallbackShape({ size }: ShapeProps) {
  return (
    <Shape size={size}>
      <rect x={4} y={4} width={16} height={16} rx={3} stroke="currentColor" strokeWidth={1.7} />
    </Shape>
  )
}

const SHAPE: Record<KindGlyphName, (props: ShapeProps) => ReactElement> = {
  group: GroupShape,
  doc: DocShape,
  plugins: PluginsShape,
  memory: MemoryShape,
  agent: AgentShape,
  data: DataShape,
  library: LibraryShape,
  recipe: RecipeShape,
  skill: SkillShape,
  table: TableShape,
  connection: ConnectionShape,
  app: AppShape,
  collection: CollectionShape,
  metric: MetricShape,
  flag: FlagShape,
  bulb: BulbShape,
  fallback: FallbackShape,
}

export function KindGlyph({ kind, size }: KindGlyphProps) {
  const Glyph = SHAPE[kind]
  return <Glyph size={size} />
}
