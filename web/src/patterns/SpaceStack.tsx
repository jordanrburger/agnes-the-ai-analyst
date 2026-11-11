import { Layers as LayersIcon } from '@keboola/design/icons'
import './SpaceStack.css'

export interface SpaceStackCover {
  id: string
  title: string
}

export interface SpaceStackProps {
  covers: SpaceStackCover[]
  ratio?: string
  loading?: boolean
}

const LINES = [92, 100, 84, 96, 58]

export function SpaceStack({ covers, ratio = '16 / 10', loading = false }: SpaceStackProps) {
  const shown = covers.slice(0, 3)
  return (
    <div className="space-stack" aria-hidden="true" style={{ aspectRatio: ratio }}>
      <span className="space-stack__glow" />
      {shown.length === 0 ? (
        <span className="space-stack__empty">
          <LayersIcon size={26} strokeWidth={1.5} />
        </span>
      ) : (
        <span className="space-stack__fan" data-count={shown.length}>
          {shown
            .map((cover, index) => (
              <span key={cover.id} className="space-stack__sheet" data-depth={index}>
                <span className="space-stack__title">
                  {loading ? '' : cover.title || 'Untitled artifact'}
                </span>
                <span className="space-stack__lines">
                  {LINES.map((width, line) => (
                    <span key={line} className="space-stack__line" style={{ width: `${width}%` }} />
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
