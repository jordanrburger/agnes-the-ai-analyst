import type { ReactNode } from 'react'
import { sheetLines } from './PageSheet'
import './SpaceFolderCard.css'

export interface SpaceFolderCardProps {
  seed: string
  titles: string[]
  cover?: string | null
  label?: string
  overlay?: ReactNode
  drawer?: ReactNode
  select?: ReactNode
  actions?: ReactNode
  selecting?: boolean
  checked?: boolean
  pocket?: (sheets: ReactNode) => ReactNode
  children: ReactNode
}

type Sheet = { key: string; title?: string; cover?: string }

export function SpaceFolderCard({
  seed,
  titles,
  cover,
  label,
  overlay,
  drawer,
  select,
  actions,
  selecting = false,
  checked = false,
  pocket,
  children,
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
      {label && <span className="space-folder-card__label">{label}</span>}
      <div className="space-folder-card__pocket" aria-hidden="true">
        {pocket ? pocket(drawn) : drawn}
      </div>
      <div className="space-folder-card__front">{children}</div>
      {overlay && <div className="space-folder-card__overlay">{overlay}</div>}
      {select && (
        <span className="space-folder-card__select card-control card-control--select">
          {select}
        </span>
      )}
      {actions && (
        <span className="space-folder-card__actions card-control" data-row-actions>
          {actions}
        </span>
      )}
      {drawer}
    </div>
  )
}
