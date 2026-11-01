import { CheckIcon, XIcon } from '@keboola/design/icons'
import type { ReactNode } from 'react'
import { useSectionSubheadingTag } from './PaneHost'

export interface FitGuideProps {
  fits: ReactNode[]
  misfits: ReactNode[]
  fitsLabel?: string
  misfitsLabel?: string
  labelAs?: 'h3' | 'h4'
}

function Panel({
  tone,
  label,
  items,
  labelAs: Label,
}: {
  tone: 'fit' | 'misfit'
  label: string
  items: ReactNode[]
  labelAs: 'h3' | 'h4'
}) {
  const Icon = tone === 'fit' ? CheckIcon : XIcon
  return (
    <section className="fit-guide__panel" data-tone={tone} aria-label={label}>
      <Label className="fit-guide__label">{label}</Label>
      <ul className="fit-guide__items">
        {items.map((item, i) => (
          <li key={i}>
            <Icon className="fit-guide__icon" aria-hidden="true" />
            <span>{item}</span>
          </li>
        ))}
      </ul>
    </section>
  )
}

export function FitGuide({
  fits,
  misfits,
  fitsLabel = 'Good fit for',
  misfitsLabel = 'Not a fit for',
  labelAs,
}: FitGuideProps) {
  const sectionSubheading = useSectionSubheadingTag()
  const tag = labelAs ?? sectionSubheading
  if (fits.length === 0 && misfits.length === 0) return null
  return (
    <div className="fit-guide">
      {fits.length > 0 && <Panel tone="fit" label={fitsLabel} items={fits} labelAs={tag} />}
      {misfits.length > 0 && (
        <Panel tone="misfit" label={misfitsLabel} items={misfits} labelAs={tag} />
      )}
    </div>
  )
}
