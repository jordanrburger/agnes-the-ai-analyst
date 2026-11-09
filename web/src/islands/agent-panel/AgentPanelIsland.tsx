import { useEffect, useRef, useState } from 'react'
import { Button } from '@keboola/design'
import { SidePanel, StateView, useNarrow } from '../../patterns'
import { LogoOrMonogram } from '../../patterns/LogoOrMonogram'
import { ApiError } from '../../api/errors'
import {
  useAgentPanelData,
  type AgentPanel,
  type AgentPanelApi,
  type PanelTab,
} from '../../features/agent-panel/api'
import { InstructionsTab } from '../../features/agent-panel/InstructionsTab'
import { SchedulesTab } from '../../features/agent-panel/SchedulesTab'
import { TAB_LABEL, relationLine } from '../../features/agent-panel/model'
import type { HandoffsApi } from '../../features/agent-handoffs/api'
import { HandoffsTab } from '../../features/agent-handoffs/HandoffsTab'
import type { AgentSchedulesApi } from '../../features/agent-schedules/api'
import type { StandingApi } from '../../features/personal-agent/standing'
import { AboutTab } from './AboutTab'
import {
  CLOSE,
  CONTEXT,
  OPEN,
  SHOWN,
  SIDE_PANEL_OPEN,
  TENANT,
  asContextAgent,
  asPanelTarget,
  type PanelTarget,
} from './events'

const FALLBACK_TABS: PanelTab[] = ['about']

export interface PanelApis {
  panel: AgentPanelApi
  schedules: AgentSchedulesApi
  standing: StandingApi
  handoffs: HandoffsApi
}

export function AgentPanelIsland({ mount, api }: { mount: HTMLElement; api: PanelApis }) {
  const [target, setTarget] = useState<PanelTarget | null>(null)
  const returnFocus = useRef<HTMLElement | null>(null)
  const phone = useNarrow()
  const docked = mount.dataset.placement === 'docked' && !phone

  useEffect(() => {
    const onOpen = (e: Event) => {
      const next = asPanelTarget((e as CustomEvent).detail)
      if (!next) return
      returnFocus.current =
        document.activeElement instanceof HTMLElement ? document.activeElement : null
      setTarget(next)
      document.dispatchEvent(new CustomEvent(SIDE_PANEL_OPEN, { detail: TENANT }))
    }
    const onClose = () => setTarget(null)
    const onTenant = (e: Event) => {
      if ((e as CustomEvent).detail !== TENANT) setTarget(null)
    }
    const onContext = (e: Event) => {
      const agentId = asContextAgent((e as CustomEvent).detail)
      setTarget((t) => (t && t.agentId !== agentId ? null : t))
    }
    document.addEventListener(OPEN, onOpen)
    document.addEventListener(CLOSE, onClose)
    document.addEventListener(SIDE_PANEL_OPEN, onTenant)
    document.addEventListener(CONTEXT, onContext)
    mount.dataset.ready = '1'
    return () => {
      delete mount.dataset.ready
      document.removeEventListener(OPEN, onOpen)
      document.removeEventListener(CLOSE, onClose)
      document.removeEventListener(SIDE_PANEL_OPEN, onTenant)
      document.removeEventListener(CONTEXT, onContext)
    }
  }, [mount])

  useEffect(() => {
    mount.hidden = target === null
  }, [target, mount])

  const shownAgent = target?.agentId ?? null
  useEffect(() => {
    const detail = shownAgent ? { agentId: shownAgent, docked } : null
    document.dispatchEvent(new CustomEvent(SHOWN, { detail }))
  }, [shownAgent, docked])

  if (!target) return null
  const close = () => {
    setTarget(null)
    returnFocus.current?.focus()
  }
  return (
    <PanelBody key={target.agentId} api={api} target={target} docked={docked} onClose={close} />
  )
}

export function PanelBody({
  api,
  target,
  docked,
  onClose,
}: {
  api: PanelApis
  target: PanelTarget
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
              <a href={settings.href}>{settings.label}</a>
            </Button>
            {builder ? (
              <Button asChild variant="invisible" size="small">
                <a href={builder}>Open in the agent builder</a>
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
  schedules,
  standing,
  handoffs,
  onEditing,
}: {
  query: { data?: AgentPanel; isPending: boolean; error: Error | null }
  tab: PanelTab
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
            <AboutTab panel={panel} />
          )}
        </div>
      ))}
    </>
  )
}
