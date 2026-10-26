import { Note } from '../../patterns'
import type { DecisionWarning } from './format'

export function DecisionWarnings({ warnings }: { warnings: DecisionWarning[] }) {
  return (
    <Note
      heading="Before you approve"
      items={warnings.map((warning) => ({
        id: warning.code,
        tone: 'warn',
        title: warning.text,
      }))}
    />
  )
}
