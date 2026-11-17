import type { ReactNode } from 'react'
import { sheetLines } from './PageSheet'
import './SpaceFolderCard.css'

export interface SpaceFolderCardProps {
  seed: string
  titles: string[]
  cover?: string | null
  head: ReactNode
  label?: ReactNode
  badges?: ReactNode
  details?: ReactNode
  select?: ReactNode
  actions?: ReactNode
  selecting?: boolean
  checked?: boolean
  pocket?: (sheets: ReactNode) => ReactNode
}

type Sheet = { key: string; title?: string; cover?: string }

export function SpaceFolderCard({
  seed,
  titles,
  cover,
  head,
  label,
  badges,
  details,
  select,
  actions,
  selecting = false,
  checked = false,
  pocket,
}: SpaceFolderCardProps) {
  const sheets: Sheet[] = [
    ...(cover ? [{ key: 'cover', cover }] : []),
    ...titles.map((title, index) => ({ key: `${seed}-${index}`, title })),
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
            data-cover={sheet.cover ? '' : undefined}
          >
            {sheet.cover ? (
              <img src={sheet.cover} alt="" loading="lazy" decoding="async" />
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
    <div
      className="space-folder-card"
      data-selecting={selecting ? '' : undefined}
      data-checked={checked ? '' : undefined}
    >
      <span className="space-folder-card__back" aria-hidden="true" />
      <div className="space-folder-card__head">{head}</div>
      <div className="space-folder-card__pocket">
        <span aria-hidden="true">{pocket ? pocket(drawn) : drawn}</span>
        {actions && (
          <span className="space-folder-card__actions card-control" data-row-actions>
            {actions}
          </span>
        )}
      </div>
      <div className="space-folder-card__front">
        {badges}
        {label && <div className="space-folder-card__label">{label}</div>}
        {details && (
          <div className="card-dock__reveal">
            <div className="card-dock__clip">
              <div className="card-dock__details">{details}</div>
            </div>
          </div>
        )}
      </div>
      {select && (
        <span className="space-folder-card__select card-control card-control--select">
          {select}
        </span>
      )}
    </div>
  )
}
