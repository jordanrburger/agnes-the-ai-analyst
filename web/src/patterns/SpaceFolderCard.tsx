import type { ReactNode } from 'react'
import { sheetLines } from './PageSheet'
import './SpaceFolderCard.css'

export interface SpaceFolderCardProps {
  seed: string
  titles: string[]
  pictures?: (string | null | undefined)[]
  cover?: string | null
  badges?: ReactNode
  select?: ReactNode
  actions?: ReactNode
  pocket?: (sheets: ReactNode) => ReactNode
}

type Sheet = { key: string; title?: string; cover?: string; picture?: string }

export function SpaceFolderCard({
  seed,
  titles,
  pictures,
  cover,
  badges,
  select,
  actions,
  pocket,
}: SpaceFolderCardProps) {
  const sheets: Sheet[] = [
    ...(cover ? [{ key: 'cover', cover }] : []),
    ...titles.map((title, index) => ({
      key: `${seed}-${index}`,
      title,
      picture: pictures?.[index] ?? undefined,
    })),
  ].slice(0, 3)
  const drawn = (
    <span className="space-folder-card__sheets" data-count={sheets.length}>
      {sheets.length === 0 ? (
        <span className="space-folder-card__ghost" />
      ) : (
        sheets.map((sheet, index) => (
          <span
            key={sheet.key}
            className="space-folder-card__sheet page-sheet"
            data-slot={index}
            data-cover={sheet.cover || sheet.picture ? '' : undefined}
          >
            {sheet.picture ? (
              <img
                src={sheet.picture}
                width={1200}
                height={630}
                alt=""
                loading="lazy"
                decoding="async"
              />
            ) : sheet.cover ? (
              <img
                src={sheet.cover}
                srcSet={
                  sheet.cover.startsWith('data:')
                    ? undefined
                    : `${sheet.cover}&w=480 480w, ${sheet.cover} 1200w`
                }
                sizes={
                  sheet.cover.startsWith('data:') ? undefined : '(max-width: 640px) 100vw, 33vw'
                }
                width={1200}
                height={630}
                alt=""
                loading="lazy"
                decoding="async"
              />
            ) : (
              <>
                <span className="space-folder-card__sheet-title">
                  {sheet.title || 'Untitled artifact'}
                </span>
                <span className="page-sheet__lines">
                  {sheetLines(sheet.key, 4).map((width, line) => (
                    <span key={line} className="page-sheet__line" style={{ width: `${width}%` }} />
                  ))}
                </span>
              </>
            )}
          </span>
        ))
      )}
    </span>
  )
  return (
    <div className="space-folder-card">
      <span className="space-folder-card__back" aria-hidden="true" />
      <div className="space-folder-card__pocket">
        <span aria-hidden="true">{pocket ? pocket(drawn) : drawn}</span>
      </div>
      <div className="space-folder-card__front">{badges}</div>
      {actions && (
        <span className="space-folder-card__actions card-control" data-row-actions>
          {actions}
        </span>
      )}
      {select && (
        <span className="space-folder-card__select card-control card-control--select">
          {select}
        </span>
      )}
    </div>
  )
}
