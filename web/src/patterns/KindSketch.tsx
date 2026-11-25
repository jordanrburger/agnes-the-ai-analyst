import type { CSSProperties } from 'react'
import './KindSketch.css'

export type SketchKind = 'page' | 'report' | 'deck' | 'sheet' | 'app'

export interface KindSketchProps {
  kind: SketchKind
  seed: string
  title?: string | null
}

function random(seed: string): () => number {
  let hash = 2166136261
  for (const char of seed) hash = Math.imul(hash ^ char.charCodeAt(0), 16777619)
  return () => {
    hash = Math.imul(hash ^ (hash >>> 15), 2246822507) >>> 0
    return (hash % 10000) / 10000
  }
}

function Lines({ next, count }: { next: () => number; count: number }) {
  return (
    <>
      {Array.from({ length: count }, (_, index) => (
        <span
          key={index}
          className="kind-sketch__line"
          style={{ width: `${index === count - 1 ? 45 + next() * 20 : 78 + next() * 22}%` }}
        />
      ))}
    </>
  )
}

function Title({ title }: { title?: string | null }) {
  return <span className="kind-sketch__title">{title || 'Untitled'}</span>
}

function PageBody({ next, title }: { next: () => number; title?: string | null }) {
  const variant = Math.floor(next() * 3)
  return (
    <>
      <Title title={title} />
      {variant === 0 && (
        <>
          <span className="kind-sketch__hero" />
          <Lines next={next} count={3} />
        </>
      )}
      {variant === 1 && (
        <>
          <Lines next={next} count={2} />
          <span className="kind-sketch__quote">
            <span className="kind-sketch__line" style={{ width: '90%' }} />
            <span className="kind-sketch__line" style={{ width: '68%' }} />
          </span>
          <Lines next={next} count={2} />
        </>
      )}
      {variant === 2 && (
        <span className="kind-sketch__split">
          <span className="kind-sketch__figure" />
          <span className="kind-sketch__stack">
            <Lines next={next} count={4} />
          </span>
        </span>
      )}
    </>
  )
}

function ReportBody({ next, title }: { next: () => number; title?: string | null }) {
  return (
    <>
      <Title title={title} />
      <span className="kind-sketch__tiles">
        {[0, 1, 2].map((index) => (
          <span key={index} className="kind-sketch__tile">
            <span style={{ width: `${40 + next() * 30}%` }} />
            <span />
          </span>
        ))}
      </span>
      <span className="kind-sketch__bars">
        {Array.from({ length: 8 }, (_, index) => (
          <span key={index} style={{ height: `${30 + next() * 70}%` }} />
        ))}
      </span>
    </>
  )
}

function SheetBody({ next, title }: { next: () => number; title?: string | null }) {
  return (
    <>
      <Title title={title} />
      <span className="kind-sketch__cells">
        {Array.from({ length: 28 }, (_, index) => {
          const header = index < 4 || index % 4 === 0
          return (
            <span
              key={index}
              data-header={header ? '' : undefined}
              data-empty={!header && next() < 0.2 ? '' : undefined}
            />
          )
        })}
      </span>
    </>
  )
}

function AppBody({ next, title }: { next: () => number; title?: string | null }) {
  return (
    <>
      <Title title={title} />
      <span className="kind-sketch__tiles">
        {[0, 1, 2].map((index) => (
          <span key={index} className="kind-sketch__tile">
            <span style={{ width: `${30 + next() * 30}%` }} />
            <span />
          </span>
        ))}
      </span>
      <span className="kind-sketch__band" />
      <Lines next={next} count={2} />
    </>
  )
}

export function KindSketch({ kind, seed, title }: KindSketchProps) {
  const next = random(seed)
  const ground = {
    '--x1': `${Math.round(next() * 100)}%`,
    '--y1': `${Math.round(next() * 100)}%`,
    '--x2': `${Math.round(next() * 100)}%`,
    '--y2': `${Math.round(next() * 100)}%`,
  } as CSSProperties
  if (kind === 'deck')
    return (
      <span className="kind-sketch" data-kind={kind} aria-hidden="true" style={ground}>
        <span className="kind-sketch__slide">
          <span className="kind-sketch__slide-title">{title || 'Untitled'}</span>
          <span className="kind-sketch__accent" />
        </span>
        <span className="kind-sketch__strip">
          <span />
          <span />
          <span />
          <span />
        </span>
      </span>
    )
  return (
    <span className="kind-sketch" data-kind={kind} aria-hidden="true" style={ground}>
      <span className="kind-sketch__window">
        <span className="kind-sketch__chrome">
          <span />
          <span />
          <span />
        </span>
        <span className="kind-sketch__body">
          {kind === 'report' ? (
            <ReportBody next={next} title={title} />
          ) : kind === 'sheet' ? (
            <SheetBody next={next} title={title} />
          ) : kind === 'app' ? (
            <AppBody next={next} title={title} />
          ) : (
            <PageBody next={next} title={title} />
          )}
        </span>
      </span>
    </span>
  )
}
