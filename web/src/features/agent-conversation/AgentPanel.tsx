import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { SidePanel } from '../../patterns'
import { useAsideWidth } from '../../patterns/AsideWidth'
import type { HandoffsApi } from '../agent-handoffs/api'
import type { HandoffPermissionsApi } from '../agent-handoffs/permissionsApi'
import { HandsOffToCard } from '../agent-panel-compact/HandsOffToCard'
import { HandoffsTab } from '../agent-handoffs/HandoffsTab'
import { shownChains, useAgentChains } from '../agent-handoffs/useAgentChains'
import type { AgentSchedulesApi } from '../agent-schedules/api'
import type { ScheduleRow } from '../agent-schedules/types'
import type { AgentRun, AgentsListApi } from '../agents-list/api'
import { agentDisplayName, isRecipient, type AgentIndexRow } from '../agents-list/model'
import { ComputerTab } from '../computers/ComputerTab'
import { COMPUTERS_KEY, computersAvailable, useAgentComputer } from '../computers/api'
import { ComputerDock } from '../computers/ComputerDock'
import { useDockedComputer } from '../computers/dock'
import { AboutTab } from './AboutTab'
import { FilesTab } from './FilesTab'
import type { PanelConversation, PanelFileAction, PanelTab } from './model'
import type { RunStopping } from '../agents-list/runStop'
import { RunsTab, useRunHistory } from './RunsTab'

export function AgentPanel({
  agent,
  brand,
  schedules,
  schedulesLoading,
  client,
  runStopping,
  scheduleClient,
  onSchedulesChanged,
  sessionId = null,
  conversation,
  onClose,
  open = true,
  placement = 'docked',
  selectedRunId = null,
  onSelectRun,
  detailRunId = null,
  onDetailRun,
  onClearRun,
  onDuplicate,
  duplicating = false,
  runsTab = true,
  onManageSchedules,
  handoffs,
  handoffPermissions,
  connectionMarks = false,
}: {
  agent: AgentIndexRow
  brand: string
  schedules: ScheduleRow[]
  schedulesLoading: boolean
  client: AgentsListApi
  runStopping: RunStopping
  scheduleClient: AgentSchedulesApi
  onSchedulesChanged: () => void
  sessionId?: string | null
  conversation?: PanelConversation & { act: (request: PanelFileAction) => void }
  onClose: () => void
  open?: boolean
  placement?: 'docked' | 'overlay'
  selectedRunId?: string | null
  onSelectRun: (run: Pick<AgentRun, 'id'>) => void
  detailRunId?: string | null
  onDetailRun: (id: string | null) => void
  onClearRun?: () => void
  onDuplicate?: () => void
  duplicating?: boolean
  runsTab?: boolean
  onManageSchedules?: () => void
  handoffs?: HandoffsApi
  handoffPermissions?: HandoffPermissionsApi
  connectionMarks?: boolean
}) {
  const recipient = isRecipient(agent)
  const chains = useAgentChains(handoffs, agent.id)
  const handoffsTab = handoffs !== undefined && shownChains(chains).length > 0
  const ownRuns = useRunHistory(client, agent.slug ?? '', recipient)
  const computer = useAgentComputer(agent.id)
  const dockedId = useDockedComputer()
  const docked = computersAvailable() ? dockedId : null
  const [picked, setTab] = useState<PanelTab | null>(!runsTab ? 'about' : recipient ? null : 'runs')
  const asideWidth = useAsideWidth()
  const tab: PanelTab =
    picked ??
    (agent.slug && ownRuns.isPending
      ? 'runs'
      : (ownRuns.data?.pages[0]?.data.length ?? 0) > 0
        ? 'runs'
        : 'about')
  const body = useRef<HTMLDivElement>(null)
  const view = tab === 'runs' && detailRunId ? 'detail' : tab
  const viewRef = useRef(view)
  const scrolls = useRef<Record<string, number>>({})
  useLayoutEffect(() => {
    viewRef.current = view
    if (body.current) body.current.scrollTop = scrolls.current[view] ?? 0
  }, [view])
  useEffect(() => {
    if (detailRunId && runsTab) setTab('runs')
  }, [detailRunId, runsTab])
  const queryClient = useQueryClient()
  useEffect(() => {
    if (tab === 'computer') void queryClient.invalidateQueries({ queryKey: COMPUTERS_KEY })
  }, [tab, queryClient])
  const name = agentDisplayName(agent, brand)
  return (
    <SidePanel
      open={open}
      onOpenChange={(next) => {
        if (!next) onClose()
      }}
      docked={placement === 'docked'}
      title={name}
      closeLabel="Close agent panel"
      bodyRef={body}
      onBodyScroll={(e) => {
        scrolls.current[viewRef.current] = e.currentTarget.scrollTop
      }}
      tabs={{
        value: tab,
        onChange: (next) => {
          asideWidth?.collapse()
          setTab(next as PanelTab)
        },
        items: [
          ...(runsTab ? [{ value: 'runs', label: 'Runs' }] : []),
          { value: 'files', label: 'Files' },
          ...(computer ? [{ value: 'computer', label: 'Computer' }] : []),
          { value: 'about', label: 'About' },
          ...(handoffsTab ? [{ value: 'handoffs', label: 'Handoffs' }] : []),
        ],
      }}
    >
      <div className="agent-panel">
        {docked && !(tab === 'computer' && computer?.id === docked) ? (
          <ComputerDock computerId={docked} />
        ) : null}
        {runsTab ? (
          <div hidden={tab !== 'runs'}>
            <RunsTab
              agent={agent}
              slug={agent.slug ?? ''}
              schedules={schedules}
              schedulesLoading={schedulesLoading}
              client={client}
              runStop={runStopping}
              scheduleClient={scheduleClient}
              onSchedulesChanged={onSchedulesChanged}
              selectedId={selectedRunId}
              onSelect={onSelectRun}
              detailId={detailRunId}
              onDetail={onDetailRun}
              onClearSelected={onClearRun}
              onDuplicate={onDuplicate}
              duplicating={duplicating}
            />
          </div>
        ) : null}
        {tab === 'files' ? (
          <FilesTab agent={agent} sessionId={sessionId} conversation={conversation} />
        ) : tab === 'computer' && computer ? (
          <ComputerTab
            computer={computer}
            changeable={!recipient}
            follow={{ sessionId, agentId: agent.id }}
          />
        ) : tab === 'handoffs' && handoffs ? (
          <HandoffsTab api={handoffs} agentId={agent.id} active />
        ) : tab === 'about' ? (
          <>
            <AboutTab
              agent={agent}
              client={client}
              schedules={schedules}
              onManageSchedules={runsTab ? () => setTab('runs') : onManageSchedules}
              connectionMarks={connectionMarks}
            />
            {handoffPermissions ? (
              <HandsOffToCard
                api={handoffPermissions}
                agentId={agent.id}
                agentName={name}
                manage={!recipient}
              />
            ) : null}
          </>
        ) : null}
      </div>
    </SidePanel>
  )
}
