import { CheckIcon, XIcon } from '@keboola/design/icons'
import type { ReactNode } from 'react'
import { useSectionSubheadingTag } from './PaneHost'

export interface FitGuideProps {
  fits: ReactNode[]
  misfits: ReactNode[]
  fitsLabel?: string
  misfitsLabel?: string
}

function Panel({
  tone,
  label,
  items,
}: {
  tone: 'fit' | 'misfit'
  label: string
  items: ReactNode[]
}) {
  const Icon = tone === 'fit' ? CheckIcon : XIcon
  const Subheading = useSectionSubheadingTag()
  return (
    <section className="fit-guide__panel" data-tone={tone} aria-label={label}>
      <Subheading className="fit-guide__label">{label}</Subheading>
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
}: FitGuideProps) {
  if (fits.length === 0 && misfits.length === 0) return null
  return (
    <div className="fit-guide">
      {fits.length > 0 && <Panel tone="fit" label={fitsLabel} items={fits} />}
      {misfits.length > 0 && <Panel tone="misfit" label={misfitsLabel} items={misfits} />}
    </div>
  )
}
