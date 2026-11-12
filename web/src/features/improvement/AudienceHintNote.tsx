import { Badge } from '@keboola/design'
import { audienceHintText, SINGLE_PERSON_LABEL, teamHintText } from './audience-hint'
import type { ProposalSummary } from './types'

export function AudienceHintNote({ proposal }: { proposal: ProposalSummary }) {
  const facts = audienceHintText(proposal)
  const team = teamHintText(proposal)
  return (
    <span className="tw:inline-flex tw:flex-col tw:items-start tw:gap-1">
      {facts && <span className="tw:text-xs tw:text-muted-foreground">{facts}</span>}
      {team && <span className="tw:text-xs tw:text-muted-foreground">{team}</span>}
      {proposal.single_person_org_wide && (
        <Badge variant="pill" color="amber-inverse">
          {SINGLE_PERSON_LABEL}
        </Badge>
      )}
    </span>
  )
}
