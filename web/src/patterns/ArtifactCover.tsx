import type { CSSProperties, ReactNode } from 'react'
import { seedHash } from './identityColors'
import './ArtifactCover.css'

export type ArtifactCoverKind = 'app' | 'page'

export interface ArtifactCoverProps {
  title: string
  kind: ArtifactCoverKind
  seed: string
}

const COVER_VARIANTS = 3

export function coverVariant(seed: string): number {
  return seedHash(seed) % COVER_VARIANTS
}

const COVER_SHIFTS = [-40, -20, 0, 20, 40]

export function coverShift(seed: string): number {
  return COVER_SHIFTS[Math.floor(seedHash(seed) / COVER_VARIANTS) % COVER_SHIFTS.length] ?? 0
}

function AppGlyph() {
  return (
    <svg viewBox="0 0 120 84" aria-hidden="true" className="artifact-cover__glyph">
      <rect className="artifact-cover__pane" x="1" y="1" width="118" height="82" rx="10" />
      <line className="artifact-cover__rule" x1="1" y1="17" x2="119" y2="17" />
      <circle className="artifact-cover__dot" cx="11" cy="9" r="2.6" />
      <circle className="artifact-cover__dot" cx="19" cy="9" r="2.6" />
      <circle className="artifact-cover__dot" cx="27" cy="9" r="2.6" />
      <rect className="artifact-cover__bar" x="14" y="50" width="12" height="22" rx="3" />
      <rect className="artifact-cover__bar" x="32" y="38" width="12" height="34" rx="3" />
      <rect className="artifact-cover__bar" x="50" y="44" width="12" height="28" rx="3" />
      <rect className="artifact-cover__bar" x="68" y="28" width="12" height="44" rx="3" />
      <rect className="artifact-cover__line" x="88" y="30" width="20" height="5" rx="2.5" />
      <rect className="artifact-cover__line" x="88" y="42" width="16" height="5" rx="2.5" />
      <rect className="artifact-cover__line" x="88" y="54" width="20" height="5" rx="2.5" />
    </svg>
  )
}

function PageGlyph() {
  return (
    <svg viewBox="0 0 96 120" aria-hidden="true" className="artifact-cover__glyph">
      <rect className="artifact-cover__pane" x="1" y="1" width="94" height="118" rx="10" />
      <rect className="artifact-cover__bar" x="14" y="16" width="44" height="8" rx="4" />
      <rect className="artifact-cover__line" x="14" y="34" width="68" height="5" rx="2.5" />
      <rect className="artifact-cover__line" x="14" y="45" width="60" height="5" rx="2.5" />
      <rect className="artifact-cover__line" x="14" y="56" width="64" height="5" rx="2.5" />
      <polyline
        className="artifact-cover__trend"
        points="14,100 30,88 44,94 60,76 82,82"
        fill="none"
      />
    </svg>
  )
}

const GLYPHS: Record<ArtifactCoverKind, () => ReactNode> = {
  app: AppGlyph,
  page: PageGlyph,
}

export function ArtifactCover({ title, kind, seed }: ArtifactCoverProps) {
  const Glyph = GLYPHS[kind]
  const style = {
    '--ac-tone': `var(--ds-kind-${kind})`,
    '--ac-soft': `var(--ds-kind-${kind}-soft)`,
    '--ac-mark': `var(--ds-kind-${kind}-mark, var(--ds-kind-${kind}))`,
    '--ac-shift': `${coverShift(seed)}deg`,
  } as CSSProperties
  return (
    <div
      aria-hidden
      className="artifact-cover"
      data-artifact-cover={kind}
      data-variant={coverVariant(seed)}
      style={style}
    >
      <span className="artifact-cover__art">
        <Glyph />
      </span>
      {title && <span className="artifact-cover__title">{title}</span>}
    </div>
  )
}
