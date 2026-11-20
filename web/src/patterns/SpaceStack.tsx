import { sheetLines } from './PageSheet'
import './SpaceStack.css'

export interface SpaceStackCover {
  id: string
  title: string
  picture?: string | null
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
            <span
              key={cover.id}
              className="space-folder__paper page-sheet"
              data-slot={index}
              data-picture={cover.picture ? '' : undefined}
            >
              {cover.picture ? (
                <img
                  src={cover.picture}
                  srcSet={
                    cover.picture.startsWith('data:')
                      ? undefined
                      : `${cover.picture}&w=480 480w, ${cover.picture} 1200w`
                  }
                  sizes={
                    cover.picture.startsWith('data:') ? undefined : '(max-width: 640px) 100vw, 33vw'
                  }
                  width={1200}
                  height={630}
                  alt=""
                  loading="lazy"
                  decoding="async"
                />
              ) : (
                <>
                  <span className="page-sheet__heading" />
                  <span className="page-sheet__lines">
                    {sheetLines(cover.id, 3).map((width, line) => (
                      <span
                        key={line}
                        className="page-sheet__line"
                        style={{ width: `${width}%` }}
                      />
                    ))}
                  </span>
                </>
              )}
            </span>
          ))}
        </span>
        <span className="space-folder__front" />
      </span>
    </div>
  )
}
