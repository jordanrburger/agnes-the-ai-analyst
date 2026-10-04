import { RADIUS, SPACE, T, TYPE } from './styles'

export interface InspectorPreviewProps {
  title: string
  summary: string | null
}

export function InspectorPreview({ title, summary }: InspectorPreviewProps) {
  return (
    <figure
      aria-label="Summary preview"
      style={{
        margin: 0,
        aspectRatio: '16 / 9',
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
      <span style={{ ...TYPE.sectionLabel }}>Preview</span>
      <span
        style={{
          fontSize: 12,
          lineHeight: '16px',
          fontWeight: 600,
          color: T.text,
          display: '-webkit-box',
          WebkitLineClamp: 2,
          WebkitBoxOrient: 'vertical',
          overflow: 'hidden',
        }}
      >
        {title}
      </span>
      {summary && (
        <span
          style={{
            fontSize: 11,
            lineHeight: '15px',
            color: T.textSecondary,
            display: '-webkit-box',
            WebkitLineClamp: 4,
            WebkitBoxOrient: 'vertical',
            overflow: 'hidden',
          }}
        >
          {summary}
        </span>
      )}
    </figure>
  )
}
