import type { CSSProperties } from 'react'
import type { DiffLine } from './model'
import { foldText } from './model'

const TONE: Record<DiffLine['kind'], CSSProperties> = {
  add: { background: 'var(--ds-accent-success-bg)' },
  remove: { background: 'var(--ds-accent-danger-bg)' },
  context: {},
  hunk: { color: 'var(--ds-text-muted)', fontStyle: 'italic' },
  meta: {},
}

export function DiffLines({ lines }: { lines: DiffLine[] }) {
  return (
    <div
      className="tw:overflow-x-auto tw:rounded-md tw:border tw:font-mono tw:text-xs"
      role="table"
    >
      {lines.map((line, index) => (
        <div key={index} role="row" className="tw:flex tw:gap-3 tw:px-2" style={TONE[line.kind]}>
          {line.kind === 'hunk' ? (
            <span role="cell">{foldText(line.gap ?? 0)}</span>
          ) : (
            <>
              <span
                role="cell"
                className="tw:shrink-0 tw:text-right tw:text-muted-foreground"
                style={{ width: '2rem' }}
              >
                {line.oldNumber ?? ''}
              </span>
              <span
                role="cell"
                className="tw:shrink-0 tw:text-right tw:text-muted-foreground"
                style={{ width: '2rem' }}
              >
                {line.newNumber ?? ''}
              </span>
              <span role="cell" aria-hidden="true">
                {line.kind === 'add' ? '+' : line.kind === 'remove' ? '−' : ' '}
              </span>
              <span role="cell" style={{ whiteSpace: 'pre' }}>
                {line.text}
              </span>
            </>
          )}
        </div>
      ))}
    </div>
  )
}
