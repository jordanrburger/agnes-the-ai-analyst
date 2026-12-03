import { SEVERITY_WORD, type FlagSeverity } from './agentFlagModel'

/** The flag's severity as one tag everywhere: red when it blocks the close, amber when it needs a decision. */
export function FlagTag({ severity }: { severity: FlagSeverity }) {
  return (
    <span className="flag-tag" data-tone={severity === 'blocks' ? 'danger' : 'warn'}>
      {SEVERITY_WORD[severity]}
    </span>
  )
}
