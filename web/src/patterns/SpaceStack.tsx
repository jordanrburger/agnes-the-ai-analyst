import { Layers as LayersIcon } from '@keboola/design/icons'
import { ArtifactCover } from './ArtifactCover'
import './SpaceStack.css'

export interface SpaceStackCover {
  id: string
  title: string
  src?: string
}

export interface SpaceStackProps {
  covers: SpaceStackCover[]
  ratio?: string
}

export function SpaceStack({ covers, ratio = '16 / 10' }: SpaceStackProps) {
  const shown = covers.slice(0, 3)
  return (
    <div className="space-stack" aria-hidden="true" style={{ aspectRatio: ratio }}>
      {shown.length === 0 ? (
        <span className="space-stack__empty">
          <LayersIcon size={28} strokeWidth={1.5} />
        </span>
      ) : (
        <span className="space-stack__deck">
          {shown
            .map((cover, index) => (
              <span key={cover.id} className="space-stack__card" data-depth={index}>
                {cover.src ? (
                  <img src={cover.src} alt="" loading="lazy" decoding="async" />
                ) : (
                  <ArtifactCover
                    title={cover.title || 'Untitled artifact'}
                    kind="page"
                    seed={cover.id}
                  />
                )}
              </span>
            ))
            .reverse()}
        </span>
      )}
    </div>
  )
}
