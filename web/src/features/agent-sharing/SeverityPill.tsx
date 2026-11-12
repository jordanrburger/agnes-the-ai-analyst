import { Badge } from '@keboola/design'
import { LOW_RISK_HELP, SEVERITY_LABEL, SEVERITY_WORDS, type Severity } from './reviewModel'

const SEVERITY_COLOUR = {
  high: 'orange-inverse',
  review: 'amber-inverse',
  low: 'green-inverse',
  blocked: 'gray-inverse',
} as const satisfies Record<Severity, string>

export function SeverityPill({
  severity,
  inline = false,
}: {
  severity: Severity
  inline?: boolean
}) {
  return (
    <span
      className="sev"
      data-sev={severity}
      data-inline={inline ? '' : undefined}
      title={inline && severity === 'low' ? LOW_RISK_HELP : undefined}
    >
      <Badge variant="pill" color={SEVERITY_COLOUR[severity]}>
        {inline ? SEVERITY_WORDS[severity] : SEVERITY_LABEL[severity]}
      </Badge>
    </span>
  )
}
