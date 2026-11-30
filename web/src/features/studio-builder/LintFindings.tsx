import { Badge } from '@keboola/design'
import type { LintFinding } from './model'
import { AppLink } from '../../patterns/AppLink'
import { TEXT_LINK } from '../../patterns/textLink'

export function LintFindings({ findings }: { findings: LintFinding[] }) {
  if (findings.length === 0)
    return (
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        No advisory findings — looks good.
      </p>
    )
  return (
    <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-2 tw:p-0">
      {findings.map((finding, index) => (
        <li key={index} className="tw:flex tw:items-start tw:gap-2 tw:text-sm">
          <Badge variant="pill" color="gray-inverse">
            {finding.severity}
          </Badge>
          <span className="tw:flex-1">{finding.message}</span>
          {finding.doc_url && (
            <AppLink href={finding.doc_url} external className={TEXT_LINK}>
              Guideline
            </AppLink>
          )}
        </li>
      ))}
    </ul>
  )
}
