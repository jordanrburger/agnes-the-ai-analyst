import { reachNote } from './audience-hint'
import type { ProposalSummary } from './types'

export function AudienceHintNote({ proposal }: { proposal: ProposalSummary }) {
  const note = reachNote(proposal)
  return note ? <span className="tw:text-xs tw:text-muted-foreground">{note}</span> : null
}
