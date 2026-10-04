import { RADIUS, SPACE, T, TYPE } from './styles'

export interface InspectorPreviewProps {
  title: string
  summary: string | null
}

const PAPER_HEIGHT = 104

function DocumentGlyph() {
  return (
    <svg
      width={12}
      height={12}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      style={{ flex: 'none' }}
    >
      <path d="M6 3h8l5 5v13H6zM14 3v5h5M9 13h6M9 17h6" />
    </svg>
  )
}

export function InspectorPreview({ title, summary }: InspectorPreviewProps) {
  return (
    <figure
      aria-label="Summary preview"
      style={{
        margin: 0,
        height: PAPER_HEIGHT,
        borderRadius: RADIUS.item,
        background: T.surfaceSunken,
        border: `1px solid ${T.borderLight}`,
        padding: SPACE.md,
        display: 'flex',
        flexDirection: 'column',
        gap: SPACE.xs,
        overflow: 'hidden',
        boxSizing: 'border-box',
      }}
    >
      <span style={{ ...TYPE.sectionLabel, display: 'flex', alignItems: 'center', gap: SPACE.xs }}>
        <DocumentGlyph />
        Preview
      </span>
      <span
        style={{
          ...TYPE.title,
          display: '-webkit-box',
          WebkitLineClamp: 1,
          WebkitBoxOrient: 'vertical',
          overflow: 'hidden',
          overflowWrap: 'anywhere',
        }}
      >
        {title}
      </span>
      {summary && (
        <span
          style={{
            ...TYPE.meta,
            display: '-webkit-box',
            WebkitLineClamp: 2,
            WebkitBoxOrient: 'vertical',
            overflow: 'hidden',
            overflowWrap: 'anywhere',
          }}
        >
          {summary}
        </span>
      )}
    </figure>
  )
}
