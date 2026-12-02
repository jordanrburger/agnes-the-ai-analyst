import { useEffect, useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { chatColumn, ConfirmAction, Note } from '../../patterns'
import { agentSchedulesApi } from '../agent-schedules/api'
import { agentsListApi } from '../agents-list/api'
import { isRecipient, type AgentIndexRow } from '../agents-list/model'
import { useRunStopping, useStopRun } from '../agents-list/runStop'
import { useAgentProblems, useRunNow } from '../agents-list/useAgentProblems'
import { openAgentRunDetails } from '../chat/agentPage'
import { useAgentConversationHost, type AgentConversationHost } from './host'
import { rememberNoteHint } from '../agents-list/revealHints'

function Problems({
  api,
  admin,
  host,
  agent,
  onCovered,
}: {
  api: ApiClient
  admin: boolean
  host: AgentConversationHost
  agent: AgentIndexRow
  onCovered?: (runs: ReadonlySet<string>) => void
}) {
  const client = useMemo(() => agentsListApi(api), [api])
  const scheduleClient = useMemo(() => agentSchedulesApi(api), [api])
  const runStop = useRunStopping(client)
  const [stopping, setStopping] = useState<string | null>(null)
  const { schedules } = host
  const changed = () => host.onSchedulesChanged(agent.id)
  const runNow = useRunNow(scheduleClient, agent.slug ?? '', changed)
  const stop = useStopRun(client, changed)
  const { items, covered } = useAgentProblems({
    agent,
    schedules,
    isAdmin: admin,
    client,
    scheduleClient,
    runStop,
    runNow: (s) => runNow.mutate(s),
    onMarkHandled: host.onMarkHandled,
    onSchedulesChanged: changed,
    onSeeRun: (runId, scheduleId) => {
      const id = runId ?? schedules.find((s) => s.id === scheduleId)?.last_run?.id
      if (id) openAgentRunDetails(host.onRunDetails, agent.id, id, true)
      else host.onPanel(true)
    },
    onStop: setStopping,
  })
  const coveredKey = [...covered].sort().join(',')
  useEffect(() => {
    onCovered?.(new Set(coveredKey ? coveredKey.split(',') : []))
  }, [coveredKey, onCovered])
  useEffect(() => () => onCovered?.(new Set()), [onCovered])
  const remembered = !host.scheduleHint && host.schedulesReady !== false
  const shown = items.length > 0
  useEffect(() => {
    if (remembered) rememberNoteHint(agent.id, shown)
  }, [remembered, agent.id, shown])
  if (items.length === 0) return null
  return (
    <div className="chat-gutter tw:mx-auto tw:w-full tw:px-4 tw:pt-2" style={chatColumn}>
      <Note items={items} />
      {stopping ? (
        <ConfirmAction
          open
          title="Stop this run?"
          body="It ends at its next safe point."
          confirmLabel="Stop run"
          busy={stop.isPending}
          onCancel={() => setStopping(null)}
          onConfirm={() => {
            stop.mutate(stopping)
            setStopping(null)
          }}
        />
      ) : null}
    </div>
  )
}

export function AgentProblemsNote({
  api,
  admin,
  onCovered,
}: {
  api: ApiClient
  admin: boolean
  onCovered?: (runs: ReadonlySet<string>) => void
}) {
  const host = useAgentConversationHost()
  const agent = host?.agent ?? null
  if (!host || !agent || isRecipient(agent)) return null
  return <Problems api={api} admin={admin} host={host} agent={agent} onCovered={onCovered} />
}
