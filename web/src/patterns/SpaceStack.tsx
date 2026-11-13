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
      <span className="space-folder" data-count={shown.length}>
        <span className="space-folder__back" />
        <span className="space-folder__papers">
          {shown.map((cover, index) => (
            <span key={cover.id} className="space-folder__paper page-sheet" data-slot={index}>
              <span className="page-sheet__title">{cover.title || 'Untitled artifact'}</span>
              <span className="page-sheet__lines">
                {sheetLines(cover.id, 3).map((width, line) => (
                  <span key={line} className="page-sheet__line" style={{ width: `${width}%` }} />
                ))}
              </span>
            </span>
          ))}
        </span>
        <span className="space-folder__front" />
      </span>
    </div>
  )
}
