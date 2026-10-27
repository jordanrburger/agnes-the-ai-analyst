import { useQuery } from '@tanstack/react-query'
import { ListRow, SidePanel, StateView, Timestamp } from '../../../patterns'
import { collabKeys, type CollabClient, type HarnessUse } from './collabApi'
import { DECISION_WORDS, collabErrorText } from './collabCopy'

const outcomeOf = (use: HarnessUse): string => {
  if (use.decision && DECISION_WORDS[use.decision]) return DECISION_WORDS[use.decision]
  if (use.status === 'blocked') return 'Refused'
  if (use.status === 'error') return 'Did not run'
  return 'Allowed'
}

const UseRow = ({ use }: { use: HarnessUse }) => (
  <li>
    <ListRow
      interactive={false}
      title={use.request}
      clamp={2}
      sub={`${outcomeOf(use)}${use.asker?.name ? ` · asked by ${use.asker.name}` : ''}${use.reason ? ` · ${use.reason}` : ''}`}
      meta={<Timestamp value={use.created_at} />}
      tone={outcomeOf(use) === 'Refused' ? 'danger' : undefined}
    />
  </li>
)

export const HarnessUsesPanel = ({
  client,
  sessionId,
  open,
  onOpenChange,
}: {
  client: CollabClient
  sessionId: string
  open: boolean
  onOpenChange: (open: boolean) => void
}) => {
  const uses = useQuery({
    queryKey: collabKeys.uses(sessionId),
    queryFn: () => client.uses(sessionId),
    enabled: open,
    retry: false,
    meta: { errorShownInline: true },
  })
  return (
    <SidePanel
      open={open}
      onOpenChange={onOpenChange}
      title="Uses of what you lend"
      subtitle="Every time this session used your connections, data or skills, newest first, with the guard-rail decision."
    >
      {uses.isPending ? (
        <StateView state="loading" message="Loading the uses" />
      ) : uses.isError ? (
        <StateView
          state="failed"
          message={collabErrorText(uses.error, 'The uses could not be loaded. Try again.')}
        />
      ) : uses.data.length === 0 ? (
        <StateView state="empty" message="Nobody has used what you lend in this session yet." />
      ) : (
        <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0">
          {uses.data.map((use) => (
            <UseRow key={use.id} use={use} />
          ))}
        </ul>
      )}
    </SidePanel>
  )
}
