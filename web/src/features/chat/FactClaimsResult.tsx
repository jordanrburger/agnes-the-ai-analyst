import { Markdown } from '../../patterns/markdown'
import type { FactClaimsView } from './factsScope'
import { TOOL_MARKDOWN_COMPONENTS } from './toolMarkdown'
import { AppLink } from '../../patterns/AppLink'
import { TEXT_LINK } from '../../patterns/textLink'

const NOTE = 'tw:m-0 tw:text-sm tw:text-muted-foreground'

export const FactClaimsResult = ({ view }: { view: FactClaimsView }) => (
  <div className="tw:flex tw:flex-col tw:gap-2">
    {view.revealed && (
      <p className={NOTE}>Corrected by an admin — shown without its original quotes.</p>
    )}
    {view.claims.length === 0 ? (
      <p className={NOTE}>No readable evidence for this fact.</p>
    ) : (
      <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-3 tw:p-0">
        {view.claims.map((claim, index) => (
          <li key={`${index}-${claim.document}`} className="tw:flex tw:flex-col tw:gap-1">
            <blockquote className="tw:m-0 tw:border-l-2 tw:border-border tw:pl-3">
              <Markdown rhythm="chrome" components={TOOL_MARKDOWN_COMPONENTS}>
                {claim.quote}
              </Markdown>
            </blockquote>
            <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-3 tw:text-sm">
              <span className="tw:text-muted-foreground">{claim.document}</span>
              {claim.sourceUrl && (
                <AppLink href={claim.sourceUrl} external className={TEXT_LINK}>
                  Open in source
                </AppLink>
              )}
            </span>
          </li>
        ))}
      </ul>
    )}
  </div>
)
