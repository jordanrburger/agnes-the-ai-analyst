import { Layers as LayersIcon } from '@keboola/design/icons'
import { sheetLines } from './PageSheet'
import './SpaceStack.css'

export interface SpaceStackCover {
  id: string
  title: string
}

export interface SpaceStackProps {
  covers: SpaceStackCover[]
  ratio?: string
}

export function SpaceStack({ covers, ratio = '16 / 10' }: SpaceStackProps) {
  const shown = covers.slice(0, 3)
  return (
    <div
      className="space-stack page-sheet-ground"
      aria-hidden="true"
      style={{ aspectRatio: ratio }}
    >
      <span className="page-sheet-ground__glow" />
      {shown.length === 0 ? (
        <span className="space-stack__empty">
          <LayersIcon size={26} strokeWidth={1.5} />
        </span>
      ) : (
        <span className="space-stack__fan" data-count={shown.length}>
          {shown
            .map((cover, index) => (
              <span key={cover.id} className="space-stack__sheet page-sheet" data-depth={index}>
                <span className="page-sheet__title">{cover.title || 'Untitled artifact'}</span>
                <span className="page-sheet__lines">
                  {sheetLines(cover.id).map((width, line) => (
                    <span key={line} className="page-sheet__line" style={{ width: `${width}%` }} />
                  ))}
                </span>
              </span>
            ))
            .reverse()}
        </span>
      )}
    </div>
  )
}
