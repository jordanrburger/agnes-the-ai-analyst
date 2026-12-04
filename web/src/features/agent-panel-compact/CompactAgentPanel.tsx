import { Button } from '@keboola/design'
import { useQuery, useQueryClient, type Query } from '@tanstack/react-query'
import { useCallback, useEffect, useLayoutEffect, useState } from 'react'
import { ConfirmAction, SidePanel, StateView } from '../../patterns'
import type { AgentSchedulesApi } from '../agent-schedules/api'
import type { ScheduleRow } from '../agent-schedules/types'
import type { AgentsListApi } from '../agents-list/api'
import { agentDisplayName, isRecipient, type AgentIndexRow } from '../agents-list/model'
import type { PanelConversation, PanelFileAction } from '../agent-conversation/model'
import { PanelSkeleton } from '../agents-list/skeletons'
import { agentDetailKey } from '../agents-list/agentQueries'
import { unwrap } from '../../api/errors'
import { readBootstrap } from '../../bootstrap'
import { RunDetail } from '../agent-conversation/RunDetail'
import { PlaceAbout, peopleAvailable } from '../agent-panel/PlaceAbout'
import { useRunStopping, useStopRun } from '../agents-list/runStop'
import { PanelCard } from './PanelCard'
import { unitsKey } from '../people/api'
import { AboutCard } from './AboutCard'
import { ActivityCard } from './ActivityCard'
import { accessModeOf, type CompactPanelApi } from './api'
import { AdminToolsRow } from './AdminToolsCard'
import { BudgetCard } from './BudgetCard'
import { OutputsCard } from './OutputsCard'
import { ScheduleCard } from './ScheduleCard'
import { WorksWithCard } from './WorksWithCard'
import { AddDataDialog } from './AddDataDialog'
import { AddSkillDialog } from './AddSkillDialog'
import { AboutResponsibilities } from './AboutResponsibilities'
import { ReachCard } from './ReachCard'
import { TriggersBlock } from './TriggersBlock'
import { WorksWithExtras } from './WorksWithExtras'

const FIRST_PAINT_HOLD_MS = 10_000
const UNITS_QUERY = JSON.stringify(unitsKey)
const PANEL_KEYS = new Set([
  'agent-detail',
  'agent-panel-settings',
  'agent-reach',
  'agent-panel-activity',
  'agent-panel-budgets',
  'agent-panel-admin-tools',
  'agent-panel-live-session',
  'agent-panel-run-files',
])
const PANEL_PARTS = new Set(['place', 'voice', 'credentials', 'triggers'])

function walletOn(): boolean {
  try {
    return readBootstrap().switches?.wallet === true
  } catch {
    return false
  }
}

function SettleProbe({
  quick,
  onMount,
}: {
  quick: () => void
  onMount: () => (() => void) | undefined
}) {
  useLayoutEffect(quick, [quick])
  useEffect(onMount, [onMount])
  return null
}

function usePanelSettled(
  agentId: string,
  slug: string,
  sessionId: string | null,
  schedulesReady: boolean,
) {
  const queryClient = useQueryClient()
  const [settled, setSettled] = useState(false)
  const [overdue, setOverdue] = useState(false)
  useEffect(() => {
    if (schedulesReady) return
    const timer = window.setTimeout(() => setOverdue(true), FIRST_PAINT_HOLD_MS)
    return () => window.clearTimeout(timer)
  }, [schedulesReady])
  const pending = useCallback(
    (enabledOnly: boolean) =>
      queryClient.getQueryCache().findAll({
        predicate: (query: Query) =>
          query.state.status === 'pending' &&
          (!enabledOnly || !query.isDisabled()) &&
          ((PANEL_KEYS.has(String(query.queryKey[0])) &&
            (query.queryKey[1] === agentId || query.queryKey[1] === slug)) ||
            (query.queryKey[0] === 'agent-panel' &&
              PANEL_PARTS.has(String(query.queryKey[1])) &&
              (query.queryKey[2] === agentId || query.queryKey[2] === slug)) ||
            (query.queryKey[0] === 'agent-builder' &&
              query.queryKey[1] === 'channels' &&
              query.queryKey[2] === agentId) ||
            JSON.stringify(query.queryKey) === UNITS_QUERY ||
            (query.queryKey[0] === 'agent-panel-files' &&
              (sessionId === null || query.queryKey[1] === sessionId))),
      }).length > 0,
    [queryClient, agentId, slug, sessionId],
  )
  const quick = useCallback(() => {
    if (!pending(false)) setSettled(true)
  }, [pending])
  const begin = useCallback(() => {
    if (!pending(true)) {
      setSettled(true)
      return undefined
    }
    const stop = queryClient.getQueryCache().subscribe(() => {
      if (!pending(true)) setSettled(true)
    })
    const timer = window.setTimeout(() => setSettled(true), FIRST_PAINT_HOLD_MS)
    return () => {
      stop()
      window.clearTimeout(timer)
    }
  }, [queryClient, pending])
  return {
    settled: settled && (schedulesReady || overdue),
    probe: settled ? null : <SettleProbe quick={quick} onMount={begin} />,
  }
}

export function CompactAgentPanel({
  agent,
  brand,
  schedules,
  schedulesRunsAvailable,
  schedulesReady = true,
  scheduleClient,
  onSchedulesChanged,
  client,
  panelApi,
  sessionId,
  conversation,
  open,
  placement,
  onClose,
  detailRunId,
  onDetailRun,
  onAddConnection,
  onConnectSource,
  connectionMarks,
  scheduleEdit,
  onScheduleEditDone,
}: {
  agent: AgentIndexRow
  brand: string
  schedules: ScheduleRow[]
  schedulesRunsAvailable: boolean
  schedulesReady?: boolean
  scheduleClient: AgentSchedulesApi
  onSchedulesChanged: () => void
  client: AgentsListApi
  panelApi: CompactPanelApi
  sessionId: string | null
  conversation?: PanelConversation & { act: (request: PanelFileAction) => void }
  open: boolean
  placement: 'docked' | 'overlay'
  onClose: () => void
  detailRunId: string | null
  onDetailRun: (id: string | null) => void
  onAddConnection?: () => void
  onConnectSource?: (sourceId: string, fixHref: string) => void
  connectionMarks?: boolean
  scheduleEdit?: { id: string; prompt: boolean } | null
  onScheduleEditDone?: () => void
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
  const access = useQuery({
    queryKey: agentDetailKey(agent.id),
    queryFn: () =>
      unwrap(
        panelApi.client.GET('/api/v1/agents/{agent_id}', {
          params: { path: { agent_id: agent.id } },
        }),
      ),
    enabled: canManage,
    retry: false,
  })
  const allData =
    accessModeOf(access.data, 'tables_mode') === 'all' &&
    accessModeOf(access.data, 'memory_mode') === 'all'
  const allPlugins = accessModeOf(access.data, 'plugins_mode') === 'all'
  const [editing, setEditing] = useState(false)
  const [addingData, setAddingData] = useState(false)
  const [addingSkill, setAddingSkill] = useState(false)
  const queryClient = useQueryClient()
  const runStop = useRunStopping(client)
  const [stopping, setStopping] = useState<string | null>(null)
  const stop = useStopRun(client, () => {
    onSchedulesChanged()
    void queryClient.invalidateQueries({ queryKey: ['conversation-run', slug] })
  })
  const { settled, probe } = usePanelSettled(agent.id, slug, sessionId, schedulesReady)
  return (
    <SidePanel
      open={open}
      onOpenChange={(next) => {
        if (!next) onClose()
      }}
      docked={placement === 'docked'}
      title={agentDisplayName(agent, brand)}
      closeLabel="Hide panel"
      size="narrow"
      headless
      lockEscape={editing || stopping !== null}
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
            onStop={recipient || !runStop.enabled ? null : setStopping}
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
        <>
          {settled ? null : <PanelSkeleton />}
          <div className="agent-panel-compact" hidden={!settled}>
            <AboutCard
              agent={agent}
              api={panelApi}
              onEditingChange={setEditing}
              responsibilities={
                !agent.is_default ? (
                  <AboutResponsibilities
                    agentId={agent.id}
                    canEdit={!recipient && agent.mine && agent.ownership.kind === 'mine'}
                  />
                ) : undefined
              }
            />
            <WorksWithCard
              agent={agent}
              client={client}
              onAdd={onAddConnection}
              onConnect={onConnectSource}
              onRemoveConnection={
                canManage && connectionMarks
                  ? (sourceId) => panelApi.removeConnection(agent.id, sourceId)
                  : undefined
              }
              onAddData={canManage && !allData ? () => setAddingData(true) : undefined}
              onAddSkill={canManage && !allPlugins ? () => setAddingSkill(true) : undefined}
              connectionMarks={connectionMarks}
              extra={
                !recipient ? (
                  <>
                    {canManage ? (
                      <WorksWithExtras
                        api={panelApi.client}
                        agentId={agent.id}
                        personal={Boolean(agent.personal_agent)}
                        manage={canManage}
                      />
                    ) : null}
                    <AdminToolsRow api={panelApi} agentId={agent.id} />
                  </>
                ) : undefined
              }
            />
            {addingSkill ? (
              <AddSkillDialog
                api={panelApi}
                agentId={agent.id}
                onClose={() => setAddingSkill(false)}
              />
            ) : null}
            {addingData ? (
              <AddDataDialog
                api={panelApi}
                agentId={agent.id}
                onClose={() => setAddingData(false)}
              />
            ) : null}
            <ActivityCard
              agent={agent}
              client={client}
              schedules={schedules}
              onDetail={onDetailRun}
            />
            <OutputsCard agent={agent} sessionId={sessionId} conversation={conversation} />
            {recipient ? null : (
              <ScheduleCard
                slug={slug}
                schedules={schedules}
                client={scheduleClient}
                onChanged={onSchedulesChanged}
                manage={agent.editable}
                runsAvailable={schedulesRunsAvailable}
                editor={canManage ? { api: panelApi.client, agentId: agent.id } : undefined}
                edit={scheduleEdit}
                onEditDone={onScheduleEditDone}
                title="When it runs"
                extra={<TriggersBlock api={panelApi.client} slug={slug} manage={canManage} />}
              />
            )}
            {canManage ? <ReachCard api={panelApi.client} agentId={agent.id} /> : null}
            <BudgetCard
              api={panelApi}
              agentId={agent.id}
              recipient={recipient}
              wallet={walletOn()}
            />
            {peopleAvailable() && !agent.is_default ? (
              <PlaceAbout
                withResponsibilities={false}
                agentId={agent.id}
                canEdit={!recipient && agent.mine && agent.ownership.kind === 'mine'}
                frame={(part, title, body) => (
                  <PanelCard card={part} title={title}>
                    {body}
                  </PanelCard>
                )}
              />
            ) : null}
            {probe}
          </div>
        </>
      )}
      <ConfirmAction
        open={stopping !== null}
        title="Stop this run?"
        body="It ends at its next safe point."
        confirmLabel="Stop run"
        busy={stop.isPending}
        onCancel={() => setStopping(null)}
        onConfirm={() => {
          if (stopping) stop.mutate(stopping)
          setStopping(null)
        }}
      />
    </SidePanel>
  )
}
