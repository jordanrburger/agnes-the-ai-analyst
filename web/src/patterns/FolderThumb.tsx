import './FolderThumb.css'

export interface FolderThumbProps {
  label: string
  sheets: number
  cover?: string | null
}

export function FolderThumb({ label, sheets, cover }: FolderThumbProps) {
  return (
    <span className="folder-thumb" aria-hidden="true">
      <span className="folder-thumb__back" />
      <span className="folder-thumb__sheets" data-count={cover ? Math.max(1, sheets) : sheets}>
        {Array.from({ length: cover ? Math.max(1, sheets) : sheets }, (_, index) => (
          <span key={index} className="folder-thumb__sheet" data-slot={index}>
            {index === 0 && cover ? (
              <img src={cover} alt="" loading="lazy" decoding="async" />
            ) : null}
          </span>
        ))}
      </span>
      <span className="folder-thumb__front">{label}</span>
    </span>
  )
}
