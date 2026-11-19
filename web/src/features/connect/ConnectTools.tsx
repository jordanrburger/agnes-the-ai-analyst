import { PlugIcon, SparklesIcon, TerminalIcon } from '@keboola/design/icons'
import { useRef, useState, type ReactNode } from 'react'
import {
  SetupLayout,
  SetupMockRows,
  SetupMockTerminal,
  SetupPreview,
  SetupPrompts,
  SetupSteps,
} from '../../patterns'
import { AppLink } from '../../patterns/AppLink'
import { Segmented } from '../../patterns/Segmented'
import type { HomeAgent, HomeApi, HomePage } from '../home/api'
import { CliSetup } from '../home/CliSetup'
import { guideSteps } from '../home/ConnectGuide'
import { MacosApp } from '../home/MacosApp'
import { serverKey } from '../home/serverKey'
import { selectionFor, otherTools, type ToolChoice, type ToolSelection } from './tools'
import { Troubleshooting } from './Troubleshooting'

const PROMPTS = [
  'Summarise the latest documents shared with me',
  'Which of my numbers changed this week?',
  'What do we know about this client?',
]

const CHOICE_NOTE: Record<ToolChoice, string> = {
  claude:
    "Recommended · works in claude.ai and the Claude desktop app; connect once and it's in both",
  'claude-code': 'For people who already work in Claude Code',
  other: 'Codex, Cursor, VS Code and ChatGPT',
  terminal: "Advanced · for people who work with data from a terminal; most people don't need this",
}

export function useMarkSeen(client: HomeApi) {
  const marked = useRef(false)
  return () => {
    if (marked.current) return
    marked.current = true
    void client.markUseAnywhere().catch(() => undefined)
  }
}

export function useToolSelection(data: HomePage | undefined, tool: string | null) {
  const [picked, setPicked] = useState<Partial<ToolSelection>>({})
  const initial = data
    ? selectionFor(tool, data.agents, data.mcp_connector_ui)
    : ({ choice: 'claude', other: null } satisfies ToolSelection)
  return {
    choice: picked.choice ?? initial.choice,
    other: picked.other ?? initial.other,
    pickChoice: (choice: ToolChoice) => setPicked((prev) => ({ ...prev, choice })),
    pickOther: (other: string) => setPicked((prev) => ({ ...prev, other })),
  }
}

function logo(agents: HomeAgent[], ids: string[]) {
  return ids.map((id) => agents.find((agent) => agent.id === id)?.icon_url).find(Boolean) ?? null
}

function Mark({ src, fallback }: { src: string | null; fallback: ReactNode }) {
  return (
    <span className="setup-tools__mark" aria-hidden="true">
      {src ? <img src={src} alt="" /> : fallback}
    </span>
  )
}

export function ConnectChoice({
  agents,
  choice,
  onPick,
}: {
  agents: HomeAgent[]
  choice: ToolChoice
  onPick: (choice: ToolChoice) => void
}) {
  const hasOthers = otherTools(agents).length > 0
  return (
    <div className="tw:flex tw:flex-col tw:items-center">
      <Segmented
        type="single"
        className="setup-tools"
        aria-label="Choose your AI tool"
        value={choice}
        onValueChange={(next: string) => next && onPick(next as ToolChoice)}
      >
        <Segmented.Item value="claude">
          <Mark
            src={logo(agents, ['claude-desktop', 'claude-ai', 'claude-code'])}
            fallback={<SparklesIcon size={18} />}
          />
          Claude
        </Segmented.Item>
        <Segmented.Item value="claude-code">
          <Mark src={logo(agents, ['claude-code'])} fallback={<TerminalIcon size={18} />} />
          Claude Code
        </Segmented.Item>
        {hasOthers ? (
          <Segmented.Item value="other">
            <Mark src={null} fallback={<PlugIcon size={18} />} />
            Other tools
          </Segmented.Item>
        ) : null}
        <Segmented.Item value="terminal">
          <Mark src={null} fallback={<TerminalIcon size={18} />} />
          Terminal
        </Segmented.Item>
      </Segmented>
      <p className="setup-tools-note">{CHOICE_NOTE[choice]}</p>
    </div>
  )
}

function ConnectorsMock({ brand }: { brand: string }) {
  return (
    <SetupPreview
      title="What you'll see"
      frame="Claude · Customize › Connectors"
      caption={`Click Connect next to ${brand}.`}
    >
      <SetupMockRows
        action="Connect"
        rows={[
          { id: 'drive', icon: <PlugIcon size={14} />, label: 'Google Drive', status: 'Connected' },
          { id: 'brand', icon: <SparklesIcon size={14} />, label: brand, status: '', highlight: true },
          { id: 'calendar', icon: <PlugIcon size={14} />, label: 'Calendar', status: 'Connected' },
        ]}
      />
    </SetupPreview>
  )
}

function TerminalMock({ serverName }: { serverName: string }) {
  return (
    <SetupPreview
      title="What you'll see"
      frame="Claude Code"
      caption={`Choose ${serverName}, then Authenticate.`}
    >
      <SetupMockTerminal
        lines={[
          { text: '/mcp', tone: 'prompt' },
          { text: `${serverName} · needs authentication`, tone: 'warn' },
          { text: 'Authenticate', tone: 'action' },
        ]}
      />
    </SetupPreview>
  )
}

export interface ConnectBodyProps {
  client: HomeApi
  data: HomePage
  brand: string
  brandShort: string
  choice: ToolChoice
  other: string | null
  onPickOther: (id: string) => void
}

export function ConnectBody({
  client,
  data,
  brand,
  brandShort,
  choice,
  other,
  onPickOther,
}: ConnectBodyProps) {
  const markSeen = useMarkSeen(client)
  const url = `${window.location.origin}/api/mcp/http`
  const others = otherTools(data.agents)
  const pickedOther = others.find((agent) => agent.id === other) ?? others[0]

  const markOnboarded = async () => {
    await client.setOnboarded(true, 'self_acknowledged')
    window.location.reload()
  }

  const guideId = choice === 'claude' || choice === 'claude-code' ? choice : pickedOther?.id
  const steps = guideId
    ? guideSteps(guideId, brand, url, brandShort).map((step) => ({
        id: step.title,
        title: step.title,
        body: step.body,
        actions: step.actions,
        extra: step.extra,
      }))
    : []

  const trouble = (
    <>
      {choice === 'terminal' ? null : (
        <Troubleshooting
          brand={brand}
          url={url}
          topics={choice === 'claude' ? ['admin', 'permission', 'signin'] : ['signin']}
        />
      )}
      <p className="tw:m-0">
        Prefer the browser? <AppLink href="/dashboard">Go to Home</AppLink>
      </p>
    </>
  )

  const aside = (
    <>
      {choice === 'claude' ? <ConnectorsMock brand={brand} /> : null}
      {choice === 'claude-code' ? (
        <TerminalMock serverName={serverKey(brandShort || brand)} />
      ) : null}
      {choice === 'terminal' ? null : <SetupPrompts title="Then try asking" prompts={PROMPTS} />}
    </>
  )

  const main =
    choice === 'terminal' ? (
      <div className="setup-card tw:flex tw:flex-col tw:gap-8">
        <CliSetup
          client={client}
          brandShort={brandShort}
          workspaceDir={data.workspace_dir}
          automode={data.automode}
          setupScript={data.setup_script}
          cliProfileName={data.cli_profile_name}
          onboarded={data.onboarded}
          onMarkOnboarded={markOnboarded}
        />
        {data.macos_app_download ? (
          <MacosApp
            client={client}
            brandShort={brandShort}
            connectUrl={data.macos_app_connect_url}
          />
        ) : null}
      </div>
    ) : (
      <>
        {choice === 'other' && pickedOther ? (
          <Segmented
            type="single"
            size="small"
            className="setup-subtools"
            aria-label="Choose another tool"
            value={pickedOther.id}
            onValueChange={(value: string) => value && onPickOther(value)}
          >
            {others.map((agent) => (
              <Segmented.Item key={agent.id} value={agent.id}>
                {agent.label}
              </Segmented.Item>
            ))}
          </Segmented>
        ) : null}
        <SetupSteps key={guideId} steps={steps} label={`Set up ${brand}`} />
      </>
    )

  return (
    <div
      onClickCapture={(event) => {
        if (event.target instanceof Element && event.target.closest('a, button')) markSeen()
      }}
    >
      <SetupLayout main={main} aside={aside} below={trouble} />
    </div>
  )
}
