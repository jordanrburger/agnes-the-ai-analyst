import { AppLink } from '../../patterns/AppLink'
import { relativeAgo } from '../../patterns/moment'
import { TEXT_LINK } from '../../patterns/textLink'
import type { BrainSource } from './model'

export const brainSourcesOf = (sources: { brain?: BrainSource[] | null } | undefined) =>
  (sources?.brain ?? []).slice(0, 3)

export const taughtWords = (line: BrainSource, now: Date = new Date()) =>
  line.taught_by && line.changed_at
    ? `taught by ${line.taught_by}, ${relativeAgo(line.changed_at, now)}`
    : ''

export const BrainSourceLines = ({ lines }: { lines: BrainSource[] }) => (
  <>
    {lines.map((line) => {
      const taught = taughtWords(line)
      return (
        <p key={line.page_id} className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          From the Brain ·{' '}
          {line.url ? (
            <AppLink href={line.url} external className={`${TEXT_LINK} pattern-hit`}>
              {line.title}
            </AppLink>
          ) : (
            line.title
          )}
          {taught ? ` · ${taught}` : null}
        </p>
      )
    })}
  </>
)
