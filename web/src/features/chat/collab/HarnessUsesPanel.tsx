import { useQuery } from '@tanstack/react-query'
import { ActivityList, SidePanel, StateView, type FeedStatus } from '../../../patterns'
import { collabKeys, type CollabClient, type HarnessUse } from './collabApi'
import { collabErrorText } from './collabCopy'

const statusOf = (use: HarnessUse): FeedStatus => {
  if (use.status === 'error') return { tone: 'failed' }
  if (use.decision === 'ask' || use.status === 'pending') return { tone: 'needs-you' }
  if (use.decision === 'refuse' || use.status === 'blocked') {
    return { tone: 'stopped', label: 'Declined' }
  }
  return { tone: 'ready', label: 'Allowed' }
}

const subOf = (use: HarnessUse): string =>
  [use.asker?.name ? `Asked by ${use.asker.name}` : null, use.reason].filter(Boolean).join('. ')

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
      subtitle="Every time this session used your connections, data or skills, with the decision your guard rails gave."
    >
      {uses.isError ? (
        <StateView
          state="failed"
          message={collabErrorText(uses.error, 'The uses could not be loaded. Try again.')}
        />
      ) : (
        <ActivityList
          label="Uses of what you lend"
          layout="feed"
          items={uses.data ?? []}
          loading={uses.isPending}
          loadingMessage="Loading the uses"
          emptyMessage="Nobody has used what you lend in this session yet."
          id={(use) => use.id}
          moment={(use) => use.created_at}
          status={statusOf}
          title={(use) => use.request}
          sub={subOf}
          foldKey={(use) => `${use.tool}:${use.decision ?? use.status}`}
          clamp={2}
          onActivate={() => undefined}
        />
      )}
    </SidePanel>
  )
}
