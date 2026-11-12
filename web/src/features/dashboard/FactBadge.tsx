import { Badge } from '@keboola/design'
import type { RowFact, RowFactTone } from './rowFacts'

const FACT_COLOR: Record<RowFactTone, 'blue-inverse' | 'orange-inverse' | 'gray-inverse'> = {
  now: 'blue-inverse',
  late: 'orange-inverse',
  related: 'gray-inverse',
}

export function FactBadge({ fact }: { fact: RowFact }) {
  return (
    <span className="landing-day__fact">
      <Badge variant="pill" color={FACT_COLOR[fact.tone]}>
        {fact.label}
      </Badge>
    </span>
  )
}
