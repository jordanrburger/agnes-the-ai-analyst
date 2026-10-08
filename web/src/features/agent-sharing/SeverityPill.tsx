import { SEVERITY_LABEL, type Severity } from './reviewModel'

/** The request's severity as a dot and a word: danger for high, warning for review, success for
    low, neutral for blocked. */
export function SeverityPill({ severity }: { severity: Severity }) {
  return (
    <span className="sev" data-sev={severity}>
      <i aria-hidden />
      {SEVERITY_LABEL[severity]}
    </span>
  )
}
