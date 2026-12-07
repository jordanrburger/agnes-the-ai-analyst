import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import {
  ActivityList,
  FactList,
  SidePanel,
  SidePanelSection,
  StateView,
  Timestamp,
  type FeedStatus,
} from '../../../patterns'
import { collabKeys, type CollabClient, type HarnessUse } from './collabApi'
import { collabErrorText } from './collabCopy'

const statusOf = (use: HarnessUse): FeedStatus => {
  if (use.decision === 'ask' || use.status === 'pending') return { tone: 'needs-you' }
  if (use.status === 'error') return { tone: 'failed', label: 'Did not run' }
  if (use.decision === 'refuse' || use.status === 'blocked') {
    return { tone: 'failed', label: 'Declined' }
  }
  return { tone: 'nothing-new', label: 'Allowed' }
}

const UseDetail = ({ use }: { use: HarnessUse }) => (
  <SidePanelSection title="This use">
    <FactList
      layout="columns"
      facts={[
        { label: 'Call', value: use.request },
        { label: 'Asked by', value: use.asker?.name || use.asker?.email || 'Unknown' },
        { label: 'Decision', value: statusOf(use).label ?? 'Needs you' },
        ...(use.reason ? [{ label: 'Why', value: use.reason }] : []),
        { label: 'When', value: <Timestamp value={use.created_at} /> },
      ]}
    />
  </SidePanelSection>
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
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const uses = useQuery({
    queryKey: collabKeys.uses(sessionId),
    queryFn: () => client.uses(sessionId),
    enabled: open,
    retry: false,
    meta: { errorShownInline: true },
  })
  const selected = uses.data?.find((use) => use.id === selectedId) ?? null
  return (
    <SidePanel
      open={open}
      onOpenChange={onOpenChange}
      title="Uses of what you lend"
      subtitle="Every time this session used your connections, data or skills, with the decision your guard rails gave. Pick one to see who asked and why."
    >
      {uses.isError ? (
        <StateView
          state="failed"
          message={collabErrorText(uses.error, 'The uses could not be loaded.')}
          action={
            <Button variant="secondary" onClick={() => void uses.refetch()}>
              Try again
            </Button>
          }
        />
      ) : (
        <div className="tw:flex tw:flex-col tw:gap-4">
          {selected && <UseDetail use={selected} />}
          <ActivityList
            search={{
              text: (use) => [use.request, use.tool, use.asker?.name ?? ''],
              noun: { one: 'use', other: 'uses' },
            }}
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
            tag={(use) => (use.asker?.name ? `Asked by ${use.asker.name}` : undefined)}
            foldKey={(use) => `${use.tool}:${use.decision ?? use.status}`}
            clamp={2}
            selectedId={selectedId}
            onActivate={(use) => setSelectedId(use.id)}
          />
        </div>
      )}
    </SidePanel>
  )
}
