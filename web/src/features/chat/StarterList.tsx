import { Badge } from '@keboola/design'
import { ChatStarterChips, StateView } from '../../patterns'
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
    <section
      aria-label="Starter questions"
      className="tw:flex tw:w-full tw:flex-col tw:items-center tw:gap-2"
    >
      {row && row.starters.length > 0 && (
        <ChatStarterChips
          items={row.starters.map((starter) => ({
            id: starter.id,
            label: starter.label,
            reason: starter.reason || undefined,
            ariaLabel: spoken(starter),
            trailing: starter.blank ? (
              <Badge variant="pill" color="gray-inverse">
                Fill in
              </Badge>
            ) : undefined,
          }))}
          disabled={disabled}
          onPick={(id) => {
            const starter = row.starters.find((item) => item.id === id)
            if (starter) onPick(starter)
          }}
        />
      )}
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
