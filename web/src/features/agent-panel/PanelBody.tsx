import { useEffect, useState } from 'react'
import { Button } from '@keboola/design'
import { AppLink, SidePanel, StateView } from '../../patterns'
import { LogoOrMonogram } from '../../patterns/LogoOrMonogram'
import { ApiError } from '../../api/errors'
import { useAgentPanelData, type AgentPanel, type AgentPanelApi, type PanelTab } from './api'
import { InstructionsTab } from './InstructionsTab'
import { SchedulesTab } from './SchedulesTab'
import { TAB_LABEL, relationLine } from './model'
import type { HandoffsApi } from '../agent-handoffs/api'
import { HandoffsTab } from '../agent-handoffs/HandoffsTab'
import type { AgentSchedulesApi } from '../agent-schedules/api'
import type { StandingApi } from '../personal-agent/standing'
import { AboutTab } from './AboutTab'

const FALLBACK_TABS: PanelTab[] = ['about']

export interface PanelApis {
  panel: AgentPanelApi
  schedules: AgentSchedulesApi
  standing: StandingApi
  handoffs: HandoffsApi
}

export function PanelBody({
  api,
  target,
  docked,
  onClose,
}: {
  api: PanelApis
  target: { agentId: string; tab?: string }
  docked: boolean
  onClose: () => void
}) {
  const query = useAgentPanelData(api.panel, target.agentId)
  const tabs = query.data?.tabs ?? FALLBACK_TABS
  const [chosen, setChosen] = useState<string | undefined>(target.tab)
  const tab = tabs.find((t) => t === chosen) ?? tabs[0]
  const [editing, setEditing] = useState(false)
  const loaded = query.data
  const settings = loaded?.personal_settings_path
    ? { href: loaded.personal_settings_path, label: 'Agent settings' }
    : loaded?.builder_path
      ? { href: loaded.builder_path, label: 'Settings' }
      : null
  const builder = loaded?.personal_settings_path && loaded.builder_path ? loaded.builder_path : null
  const panel = (
    <SidePanel
      open
      docked={docked}
      lockEscape={editing}
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
      title={loaded?.name ?? 'Agent panel'}
      subtitle={loaded ? relationLine(loaded) : undefined}
      lead={
        loaded ? <LogoOrMonogram name={loaded.name} seed={loaded.agent_id} size={28} /> : undefined
      }
      leadEnd={
        settings ? (
          <span className="tw:flex tw:items-center tw:gap-2">
            <Button asChild variant="secondary" size="small">
              <AppLink href={settings.href}>{settings.label}</AppLink>
            </Button>
            {builder ? (
              <Button asChild variant="invisible" size="small">
                <AppLink href={builder}>Open in the agent builder</AppLink>
              </Button>
            ) : null}
          </span>
        ) : undefined
      }
      closeLabel="Close agent panel"
      tabs={{
        label: 'Agent panel sections',
        value: tab ?? 'about',
        onChange: setChosen,
        items: tabs.map((t) => ({ value: t, label: TAB_LABEL[t] })),
      }}
    >
      <Body
        query={query}
        tab={tab ?? 'about'}
        panelApi={api.panel}
        schedules={api.schedules}
        standing={api.standing}
        handoffs={api.handoffs}
        onEditing={setEditing}
      />
    </SidePanel>
  )
  return docked ? <div className="agent-panel-frame">{panel}</div> : panel
}

function Body({
  query,
  tab,
  panelApi,
  schedules,
  standing,
  handoffs,
  onEditing,
}: {
  query: { data?: AgentPanel; isPending: boolean; error: Error | null }
  tab: PanelTab
  panelApi: AgentPanelApi
  schedules: AgentSchedulesApi
  standing: StandingApi
  handoffs: HandoffsApi
  onEditing: (editing: boolean) => void
}) {
  const [visited, setVisited] = useState<readonly PanelTab[]>([tab])
  useEffect(() => {
    setVisited((now) => (now.includes(tab) ? now : [...now, tab]))
  }, [tab])
  if (query.isPending) return <StateView state="loading" message="Loading the agent…" />
  if (query.error || !query.data) {
    const gone = query.error instanceof ApiError && query.error.status === 404
    return (
      <StateView
        state={gone ? 'not_found' : 'failed'}
        message={
          gone ? 'This agent isn’t available to you.' : 'Couldn’t load the agent. Try again.'
        }
      />
    )
  }
  const panel = query.data
  const shown = visited.includes(tab) ? visited : [...visited, tab]
  return (
    <>
      {shown.map((t) => (
        <div key={t} hidden={t !== tab}>
          {t === 'schedules' ? (
            <SchedulesTab api={schedules} agentId={panel.agent_id} active={t === tab} />
          ) : t === 'handoffs' ? (
            <HandoffsTab api={handoffs} agentId={panel.agent_id} active={t === tab} />
          ) : t === 'instructions' ? (
            <InstructionsTab
              api={standing}
              panel={panel}
              active={t === tab}
              onEditing={onEditing}
            />
          ) : (
            <AboutTab panel={panel} api={panelApi} />
          )}
        </div>
      ))}
    </>
  )
}
