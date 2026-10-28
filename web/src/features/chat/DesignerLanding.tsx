import type { ReactNode } from 'react'
import { DESIGNER_LABEL } from './designerStarters'

export const DesignerLanding = ({
  composer,
  starters,
}: {
  composer: ReactNode
  starters: ReactNode
}) => (
  <section
    aria-label={DESIGNER_LABEL}
    className="tw:mx-auto tw:flex tw:w-full tw:flex-col tw:items-center tw:gap-3 tw:px-4 tw:py-8 tw:text-center"
    style={{ maxWidth: 784, marginBlock: 'auto' }}
  >
    <h1 className="tw:m-0 tw:text-2xl tw:font-semibold">{DESIGNER_LABEL}</h1>
    <p className="tw:m-0 tw:max-w-prose tw:text-sm tw:text-muted-foreground">
      Ask for a change to this workflow, or ask what it does. Every change is saved as a draft that
      you review before it can run.
    </p>
    <div className="tw:w-full tw:pt-3 tw:text-left">{composer}</div>
    {starters}
  </section>
)
