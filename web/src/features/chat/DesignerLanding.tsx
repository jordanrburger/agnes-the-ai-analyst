import type { ReactNode } from 'react'
import { DESIGNER_LABEL } from './designerStarters'

export const DesignerLanding = ({
  composer,
  starters,
  proposes = false,
}: {
  composer: ReactNode
  starters: ReactNode
  proposes?: boolean
}) => (
  <section
    aria-label={DESIGNER_LABEL}
    className="chat-gutter tw:mx-auto tw:flex tw:w-full tw:flex-col tw:items-center tw:gap-3 tw:px-4 tw:py-8 tw:text-center"
    style={{ maxWidth: 784, marginBlock: 'auto' }}
  >
    <p className="tw:m-0 tw:max-w-prose tw:text-sm tw:text-muted-foreground">
      {proposes
        ? 'Ask for a change to this workflow, what it does or what happened in a run. Changes go into your unsaved copy in the diagram, where you can undo them; nothing is saved until you save it.'
        : 'Ask for a change to this workflow, what it does or what happened in a run. Every change is saved as a new version that you review before it can run.'}
    </p>
    <div className="tw:w-full tw:pt-3 tw:text-left">{composer}</div>
    {starters}
  </section>
)
