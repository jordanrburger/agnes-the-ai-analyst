import { Badge } from '@keboola/design'
import type { SourceClaim } from './model'
import { originOf } from './sources'

export const AssumptionsList = ({ assumptions }: { assumptions: readonly SourceClaim[] }) => (
  <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-2 tw:p-0">
    {assumptions.map((claim, index) => {
      const origin = originOf(claim.origin)
      return (
        <li
          key={`${index}-${claim.ref}`}
          aria-label={`assumes ${claim.ref}, ${origin.label}`}
          className="tw:flex tw:flex-col tw:gap-1 tw:text-sm"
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
)
