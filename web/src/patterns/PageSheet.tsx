import type { ComponentProps, ReactNode, Ref } from 'react'
import { seedHash } from './identityColors'
import './PageSheet.css'

const LINE_WIDTHS = [100, 96, 92, 88, 84, 78, 72, 64, 58]

export function sheetLines(seed: string, count = 5): number[] {
  const hash = seedHash(seed)
  return Array.from({ length: count }, (_, i) => {
    const pick = (hash >>> (i * 3)) % LINE_WIDTHS.length
    return i === count - 1 ? Math.min(LINE_WIDTHS[pick]!, 64) : LINE_WIDTHS[pick]!
  })
}

function PageSheetLines({ seed, heading = false }: { seed: string; heading?: boolean }) {
  return (
    <span className="page-sheet__lines">
      {heading && <span className="page-sheet__heading" />}
      {sheetLines(seed).map((width, line) => (
        <span key={line} className="page-sheet__line" style={{ width: `${width}%` }} />
      ))}
    </span>
  )
}

function PageSketch() {
  return (
    <span className="page-sheet__sketch">
      <span className="page-sheet__tiles">
        <span />
        <span />
        <span />
      </span>
      <span className="page-sheet__block" />
    </span>
  )
}

export type PageSheetProps = Omit<ComponentProps<'div'>, 'title'> & {
  title?: string
  summary?: string | null
  seed: string
  layout?: 'text' | 'page'
  glyph?: ReactNode
  sheetRef?: Ref<HTMLSpanElement>
  children?: ReactNode
}

export function PageSheet({
  title,
  summary,
  seed,
  layout = 'text',
  glyph,
  sheetRef,
  children,
  className,
  ...rest
}: PageSheetProps) {
  const text = summary?.trim()
  return (
    <div {...rest} className={['page-sheet-ground', className].filter(Boolean).join(' ')}>
      <span className="page-sheet-ground__glow" />
      <span ref={sheetRef} className="page-sheet page-sheet--single">
        <span className="page-sheet__face">
          {title && <span className="page-sheet__title">{title}</span>}
          {text && <span className="page-sheet__summary">{text}</span>}
          {!text && glyph && <span className="page-sheet__glyph">{glyph}</span>}
          {!text &&
            !glyph &&
            (layout === 'page' ? <PageSketch /> : <PageSheetLines seed={seed} heading={!title} />)}
        </span>
        {children}
      </span>
    </div>
  )
}
