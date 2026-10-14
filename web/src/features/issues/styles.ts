import type { CSSProperties } from 'react'

export const PANEL: CSSProperties = {
  padding: 'var(--space-4)',
  background: 'var(--ds-surface-dim)',
  border: '1px solid var(--ds-border-light)',
  borderRadius: 'var(--radius-lg)',
}

export const RESOLVED_BANNER: CSSProperties = {
  padding: 'var(--space-3) var(--space-4)',
  background: 'var(--ds-accent-success-bg)',
  color: 'var(--ds-accent-success-ink)',
  borderRadius: 'var(--radius-lg)',
  fontSize: 'var(--text-sm)',
}

export const EXTERNAL_ERROR: CSSProperties = {
  padding: 'var(--space-2) var(--space-3)',
  background: 'var(--ds-accent-danger-bg)',
  color: 'var(--ds-accent-danger-ink)',
  borderRadius: 'var(--radius-lg)',
  overflowWrap: 'anywhere',
}

export const REPORTER: CSSProperties = {
  fontSize: 'var(--text-sm)',
  color: 'var(--ds-text-secondary)',
}

export const CHIP: CSSProperties = {
  maxWidth: '100%',
  padding: 'var(--space-1) var(--space-2)',
  border: '1px solid var(--ds-border-light)',
  borderRadius: 'var(--radius-md)',
  background: 'var(--ds-surface-sunken)',
  fontSize: 'var(--text-xs)',
  color: 'var(--ds-text-primary)',
}

export const CHIP_ERROR: CSSProperties = {
  ...CHIP,
  borderColor: 'var(--ds-accent-danger-line)',
  background: 'var(--ds-accent-danger-bg)',
  color: 'var(--ds-accent-danger-ink)',
}

export const CHIP_NAME: CSSProperties = {
  overflow: 'hidden',
  textOverflow: 'ellipsis',
  whiteSpace: 'nowrap',
  maxWidth: '18rem',
}

export const UPLOAD_IMG: CSSProperties = {
  maxWidth: '100%',
  maxHeight: '18rem',
  borderRadius: 'var(--radius-md)',
  border: '1px solid var(--ds-border-light)',
}

export const UPLOAD_LINK: CSSProperties = {
  display: 'inline-flex',
  alignItems: 'center',
  gap: 'var(--space-1)',
  padding: 'var(--space-1) var(--space-2)',
  border: '1px solid var(--ds-border-light)',
  borderRadius: 'var(--radius-md)',
  fontSize: 'var(--text-xs)',
}

export const UPLOAD_DELETE: CSSProperties = {
  padding: '0 var(--space-1)',
  border: '1px solid var(--ds-border-light)',
  borderRadius: 'var(--radius-md)',
  background: 'var(--ds-surface)',
  color: 'var(--ds-text-muted)',
  fontSize: 'var(--text-sm)',
  lineHeight: 1.4,
}

export const FILE_REMOVED: CSSProperties = {
  padding: 'var(--space-1) var(--space-2)',
  border: '1px dashed var(--ds-border-light)',
  borderRadius: 'var(--radius-md)',
  color: 'var(--ds-text-muted)',
  fontSize: 'var(--text-xs)',
}

export const FILE_REMOVED_NOTE: CSSProperties = { fontStyle: 'italic' }

export const COMMENT: CSSProperties = {
  maxWidth: '85%',
  padding: 'var(--space-3)',
  borderRadius: 'var(--radius-lg)',
  background: 'var(--ds-surface-sunken)',
  overflowWrap: 'anywhere',
}

export const COMMENT_SUPPORT: CSSProperties = {
  ...COMMENT,
  background: 'var(--ds-support-soft)',
  boxShadow: 'inset 0 0 0 1px var(--ds-support-line)',
}

export const COMMENT_META: CSSProperties = {
  fontSize: 'var(--text-xs)',
  color: 'var(--ds-text-muted)',
}

export const COMMENT_AUTHOR: CSSProperties = {
  fontWeight: 'var(--font-semibold)',
  color: 'var(--ds-text-primary)',
}

export const COMMENT_BODY: CSSProperties = {
  fontSize: 'var(--text-sm)',
  color: 'var(--ds-text-primary)',
}

export const PLAIN_BODY: CSSProperties = {
  whiteSpace: 'pre-wrap',
  overflowWrap: 'anywhere',
  margin: 0,
}

export const PLAIN_BODY_NOTE: CSSProperties = {
  ...COMMENT_META,
  fontStyle: 'italic',
}
