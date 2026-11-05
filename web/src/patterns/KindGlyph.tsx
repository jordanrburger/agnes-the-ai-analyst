import { AgnesIcon, type AgnesIconName } from './icons/AgnesIcon'
import type { ReactElement, ReactNode } from 'react'

export type KindGlyphName =
  | 'folder'
  | 'agent_template'
  | 'definitions'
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
  | 'page'
  | 'collection'
  | 'metric'
  | 'metrics'
  | 'certified'
  | 'flag'
  | 'bulb'
  | 'question'
  | 'chat'
  | 'wallet'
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

const SET: Partial<Record<KindGlyphName, AgnesIconName>> = {
  group: 'group',
  doc: 'file',
  plugins: 'plugin',
  memory: 'memory',
  agent: 'agents',
  data: 'data',
  library: 'collection',
  recipe: 'recipe',
  skill: 'skill',
  table: 'table',
  metrics: 'metrics',
  certified: 'certified',
  connection: 'connection',
  app: 'app',
  collection: 'folder',
  folder: 'folder',
  chat: 'chat',
  wallet: 'wallet',
}

function AgentTemplateShape({ size }: ShapeProps) {
  return (
    <Shape size={size}>
      <path d="M6 3h8l4 4v14H6z" stroke="currentColor" strokeWidth={1.6} strokeLinejoin="round" />
      <path d="M14 3v4h4" stroke="currentColor" strokeWidth={1.6} />
      <rect x={8.5} y={12} width={7} height={5} rx={1.5} stroke="currentColor" strokeWidth={1.5} />
      <path
        d="M12 10.2V12M11 14.5h.01M13.5 14.5h.01"
        stroke="currentColor"
        strokeWidth={1.5}
        strokeLinecap="round"
      />
      <circle cx={12} cy={9.4} r={0.9} fill="currentColor" />
    </Shape>
  )
}

function DefinitionsShape({ size }: ShapeProps) {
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

function PageShape({ size }: ShapeProps) {
  return (
    <Stroked size={size}>
      <rect x={6} y={2.75} width={12} height={18.5} rx={2} />
      <path d="M9 7.5h6M9 11h6M9 14.5h3.5" />
    </Stroked>
  )
}

function QuestionShape({ size }: ShapeProps) {
  return (
    <Stroked size={size}>
      <circle cx={12} cy={12} r={9} />
      <path d="M9.6 9.4a2.5 2.5 0 1 1 3.6 2.2c-.7.4-1.2 1-1.2 1.8M12 16.6h.01" />
    </Stroked>
  )
}

const OWN: Partial<Record<KindGlyphName, (props: ShapeProps) => ReactElement>> = {
  page: PageShape,
  metric: MetricShape,
  flag: FlagShape,
  bulb: BulbShape,
  question: QuestionShape,
  fallback: FallbackShape,
  agent_template: AgentTemplateShape,
  definitions: DefinitionsShape,
}

export function KindGlyph({ kind, size }: KindGlyphProps) {
  const name = SET[kind]
  if (name) return <AgnesIcon name={name} size={size} />
  const Glyph = OWN[kind] ?? FallbackShape
  return <Glyph size={size} />
}
