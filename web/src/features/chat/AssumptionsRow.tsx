import { Badge, ButtonInline } from '@keboola/design'
import { ChevronDown } from '@keboola/design/icons'
import { useId, useState } from 'react'
import type { SourceClaim } from './model'
import { JUDGMENT_TITLE, judgedCount, originOf } from './sources'

export const AssumptionsRow = ({ assumptions }: { assumptions: readonly SourceClaim[] }) => {
  const [open, setOpen] = useState(false)
  const listId = useId()
  const judged = judgedCount(assumptions)
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <ButtonInline
        color="link"
        aria-expanded={open}
        aria-controls={listId}
        onClick={() => setOpen((value) => !value)}
      >
        <span className="tw:inline-flex tw:items-center tw:gap-2">
          <span className="tw:font-medium">Assumptions</span>
          <Badge>{assumptions.length}</Badge>
          {judged > 0 && <span title={JUDGMENT_TITLE}>{`${judged} on own judgment`}</span>}
          <ChevronDown
            aria-hidden
            size={14}
            style={{ transform: open ? 'rotate(180deg)' : undefined }}
          />
        </span>
      </ButtonInline>
      <ul
        id={listId}
        hidden={!open}
        className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-2 tw:p-0"
      >
        {assumptions.map((claim, index) => {
          const origin = originOf(claim.origin)
          return (
            <li
              key={`${index}-${claim.ref}`}
              aria-label={`assumes ${claim.ref}, ${origin.label}`}
              className="tw:flex tw:flex-col tw:gap-1 tw:rounded-md tw:border tw:border-border tw:px-3 tw:py-2 tw:text-sm"
            >
              <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
                <span title={origin.title}>
                  <Badge color="gray-inverse">{origin.label}</Badge>
                </span>
                <span>{claim.ref}</span>
              </span>
              {claim.why && <span className="tw:text-muted-foreground">{claim.why}</span>}
            </li>
          )
        })}
      </ul>
    </div>
  )
}
