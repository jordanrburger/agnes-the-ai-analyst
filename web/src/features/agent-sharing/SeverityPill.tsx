import { LOW_RISK_HELP, SEVERITY_LABEL, SEVERITY_WORDS, type Severity } from './reviewModel'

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
      <i aria-hidden />
      {inline ? SEVERITY_WORDS[severity] : SEVERITY_LABEL[severity]}
    </span>
  )
}
