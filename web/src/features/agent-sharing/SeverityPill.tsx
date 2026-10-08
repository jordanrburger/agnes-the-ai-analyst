import { SEVERITY_LABEL, type Severity } from './reviewModel'

export function SeverityPill({
  severity,
  inline = false,
}: {
  severity: Severity
  inline?: boolean
}) {
  return (
    <span className="sev" data-sev={severity} data-inline={inline ? '' : undefined}>
      <i aria-hidden />
      {SEVERITY_LABEL[severity]}
    </span>
  )
}
