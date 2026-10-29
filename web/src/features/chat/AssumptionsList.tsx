import { Badge } from '@keboola/design'
import type { SourceClaim } from './model'
import { originOf } from './sources'

export const AssumptionsList = ({ assumptions }: { assumptions: readonly SourceClaim[] }) => (
  <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-2 tw:p-0">
    {assumptions.map((claim, index) => {
      const origin = originOf(claim.origin)
      const judged = claim.origin === 'judgment'
      return (
        <li
          key={`${index}-${claim.ref}`}
          aria-label={`assumes ${claim.ref}, ${origin.label}`}
          className="tw:flex tw:flex-col tw:gap-0.5"
        >
          <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-2 tw:text-foreground">
            {claim.ref}
            {judged && (
              <span title={origin.title}>
                <Badge color="warning-subtle">{origin.label}</Badge>
              </span>
            )}
          </span>
          {claim.why && <span>{claim.why}</span>}
        </li>
      )
    })}
  </ul>
)
