import { Badge, SuggestedPrompt } from '@keboola/design'
import { MessageCircle } from '@keboola/design/icons'
import { StateView } from '../../patterns'
import { Note } from '../../patterns/Note'
import type { Starter, StarterRow } from './starters'

const spoken = (starter: Starter) => {
  const said = starter.reason ? `${starter.label} — ${starter.reason}` : starter.label
  return starter.blank ? `${said} — fill in the highlighted word before sending` : said
}

export const StarterList = ({
  row,
  loading,
  failure,
  disabled,
  onPick,
  onRetry,
}: {
  row: StarterRow | null
  loading: boolean
  failure: string | null
  disabled: boolean
  onPick: (starter: Starter) => void
  onRetry: (() => void) | null
}) => {
  if (loading) return <StateView state="loading" message="Loading suggestions…" />
  const empty = !row || (!row.starters.length && !row.note)
  if (empty && !failure) return null
  return (
    <section aria-label="Starter questions" className="tw:flex tw:w-full tw:flex-col tw:gap-1.5">
      {row?.starters.map((starter) => (
        <SuggestedPrompt
          key={starter.id}
          label={starter.label}
          description={starter.reason || undefined}
          trailing={
            starter.blank ? (
              <Badge variant="pill" color="gray-inverse">
                Fill in
              </Badge>
            ) : undefined
          }
          aria-label={spoken(starter)}
          icon={<MessageCircle aria-hidden size={16} />}
          disabled={disabled}
          onClick={() => onPick(starter)}
        />
      ))}
      {row?.note && <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{row.note}</p>}
      {failure && (
        <Note
          tone="danger"
          actions={onRetry ? [{ label: 'Try again', onClick: onRetry }] : undefined}
        >
          {failure}
        </Note>
      )}
    </section>
  )
}
