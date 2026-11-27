import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { SidePanel, StateView } from '../../patterns'
import type { HandoffsApi } from '../agent-handoffs/api'
import type { HandoffPermissionsApi } from '../agent-handoffs/permissionsApi'
import type { AgentSchedulesApi } from '../agent-schedules/api'
import type { ScheduleRow } from '../agent-schedules/types'
import type { AgentsListApi } from '../agents-list/api'
import {
  agentDisplayName,
  builderHref,
  isRecipient,
  type AgentIndexRow,
} from '../agents-list/model'
import type { PanelConversation, PanelFileAction } from '../agent-conversation/model'
import { RunDetail } from '../agent-conversation/RunDetail'
import { AboutCard } from './AboutCard'
import { ActivityCard } from './ActivityCard'
import type { CompactPanelApi } from './api'
import { BudgetCard } from './BudgetCard'
import { HandsOffToCard } from './HandsOffToCard'
import { InProgressCard } from './InProgressCard'
import { OutputsCard } from './OutputsCard'
import { ScheduleCard } from './ScheduleCard'
import { WorksWithCard } from './WorksWithCard'

export function CompactAgentPanel({
  agent,
  brand,
  schedules,
  schedulesRunsAvailable,
  scheduleClient,
  onSchedulesChanged,
  client,
  panelApi,
  handoffs,
  handoffPermissions,
  sessionId,
  conversation,
  open,
  placement,
  onClose,
  detailRunId,
  onDetailRun,
  onAddConnection,
  connectionMarks,
}: {
  agent: AgentIndexRow
  brand: string
  schedules: ScheduleRow[]
  schedulesRunsAvailable: boolean
  scheduleClient: AgentSchedulesApi
  onSchedulesChanged: () => void
  client: AgentsListApi
  panelApi: CompactPanelApi
  handoffs?: HandoffsApi
  handoffPermissions?: HandoffPermissionsApi
  sessionId: string | null
  conversation?: PanelConversation & { act: (request: PanelFileAction) => void }
  open: boolean
  placement: 'docked' | 'overlay'
  onClose: () => void
  detailRunId: string | null
  onDetailRun: (id: string | null) => void
  onAddConnection?: () => void
  connectionMarks?: boolean
}) {
  const slug = agent.slug ?? ''
  const owner = agent.ownership.owner_name || 'its owner'
  const recipient = isRecipient(agent)
  const detail = useQuery({
    queryKey: ['conversation-run', slug, detailRunId],
    queryFn: () => client.run(slug, detailRunId ?? ''),
    enabled: Boolean(slug) && Boolean(detailRunId),
    retry: false,
  })
  const canManage = !recipient && agent.editable && !agent.is_default
  const [editing, setEditing] = useState(false)
  return (
    <SidePanel
      open={open}
      onOpenChange={(next) => {
        if (!next) onClose()
      }}
      docked={placement === 'docked'}
      title={agentDisplayName(agent, brand)}
      closeLabel="Hide panel"
      headless
      lockEscape={editing}
    >
      {detailRunId ? (
        detail.data ? (
          <RunDetail
            run={detail.data}
            schedule={schedules.find((s) => s.id === detail.data.trigger_ref)}
            owner={owner}
            slug={slug}
            client={client}
            onBack={() => onDetailRun(null)}
            onRunAgain={null}
          />
        ) : (
          <StateView
            state={detail.isError ? 'failed' : 'loading'}
            message={detail.isError ? 'That run could not be loaded.' : 'Loading run…'}
            action={
              detail.isError ? (
                <div className="agent-panel-compact__actions">
                  <Button
                    type="button"
                    variant="secondary"
                    size="small"
                    onClick={() => onDetailRun(null)}
                  >
                    Back
                  </Button>
                  <Button
                    type="button"
                    variant="secondary"
                    size="small"
                    onClick={() => void detail.refetch()}
                  >
                    Try again
                  </Button>
                </div>
              ) : undefined
            }
          />
        )
      ) : (
        <div className="agent-panel-compact">
          <AboutCard agent={agent} api={panelApi} onEditingChange={setEditing} />
          <WorksWithCard
            agent={agent}
            client={client}
            onAdd={onAddConnection}
            connectionMarks={connectionMarks}
          />
          {handoffPermissions ? (
            <HandsOffToCard
              api={handoffPermissions}
              agentId={agent.id}
              agentName={agentDisplayName(agent, brand)}
              manage={!recipient}
            />
          ) : null}
          <ActivityCard
            agent={agent}
            client={client}
            schedules={schedules}
            onDetail={onDetailRun}
          />
          {handoffs ? <InProgressCard api={handoffs} agentId={agent.id} /> : null}
          <OutputsCard agent={agent} sessionId={sessionId} conversation={conversation} />
          {recipient ? null : (
            <ScheduleCard
              slug={slug}
              schedules={schedules}
              client={scheduleClient}
              onChanged={onSchedulesChanged}
              manage={agent.editable}
              runsAvailable={schedulesRunsAvailable}
              editHref={canManage ? `${builderHref(agent)}&section=schedules` : undefined}
            />
          )}
          <BudgetCard api={panelApi} agentId={agent.id} />
        </div>
      )}
    </SidePanel>
  )
}
