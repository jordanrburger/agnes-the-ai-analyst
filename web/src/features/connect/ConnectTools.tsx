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
import { guideSteps } from '../home/ConnectGuide'
import { MacosApp } from '../home/MacosApp'
import { OsProvider } from '../home/parts'
import { serverKey } from '../home/serverKey'
import {
  hasClaudeConnector,
  selectionFor,
  otherTools,
  type ToolChoice,
  type ToolSelection,
} from './tools'
import { TerminalAllowNote, TerminalSetup } from './TerminalSetup'
import { TerminalTroubleshooting, Troubleshooting } from './Troubleshooting'

const PROMPTS = [
  'Which data and documents can I ask you about?',
  'Summarise the latest documents shared with me',
  'Find documents about <a client name>',
]

const CHOICE_NOTE: Record<ToolChoice, string> = {
  claude:
    'Recommended · connect once to use MCP tools in Claude on the web and in Desktop chat. Check skill support below.',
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
    ? selectionFor(tool, data.agents)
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
  const hasClaude = hasClaudeConnector(agents)
  return (
    <div className="tw:flex tw:flex-col tw:items-center">
      <Segmented
        type="single"
        aria-label="Choose your AI tool"
        value={choice}
        onValueChange={(next: string) => next && onPick(next as ToolChoice)}
      >
        {hasClaude ? (
          <Segmented.Item value="claude">
            <Mark
              src={logo(agents, ['claude-desktop', 'claude-ai', 'claude-code'])}
              fallback={<SparklesIcon size={18} />}
            />
            Claude
          </Segmented.Item>
        ) : null}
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
      <p className="setup-tools-note">
        {choice === 'other' && !hasClaude ? 'Codex, Cursor and VS Code' : CHOICE_NOTE[choice]}
      </p>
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
          {
            id: 'brand',
            icon: <SparklesIcon size={14} />,
            label: brand,
            status: '',
            highlight: true,
          },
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

function ClaudeReadyMock() {
  return (
    <SetupPreview
      title="What you'll see"
      frame="Terminal"
      caption="When Claude shows its > prompt, go to step 2."
    >
      <SetupMockTerminal
        lines={[
          { text: 'Welcome to Claude Code' },
          { text: 'What can I help you with?' },
          { text: '', tone: 'prompt' },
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
    ? guideSteps(guideId, brand, url, brandShort, hasClaudeConnector(data.agents)).map((step) => ({
        id: step.title,
        title: step.title,
        body: step.body,
        actions: step.actions,
        extra: step.extra,
      }))
    : []

  const trouble = (
    <>
      {choice === 'terminal' ? (
        <TerminalTroubleshooting
          brandShort={brandShort}
          workspaceDir={data.workspace_dir}
          cliProfileName={data.cli_profile_name}
          automode={data.automode}
          extra={<TerminalAllowNote brandShort={brandShort} />}
        />
      ) : (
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
      {choice === 'terminal' ? <ClaudeReadyMock /> : null}
      <SetupPrompts title="Then try asking" prompts={PROMPTS} />
    </>
  )

  const main =
    choice === 'terminal' ? (
      <>
        <TerminalSetup
          client={client}
          brandShort={brandShort}
          workspaceDir={data.workspace_dir}
          automode={data.automode}
          setupScript={data.setup_script}
          onboarded={data.onboarded}
          onMarkOnboarded={markOnboarded}
        />
        {data.macos_app_download ? (
          <div className="setup-card">
            <MacosApp
              client={client}
              brandShort={brandShort}
              connectUrl={data.macos_app_connect_url}
            />
          </div>
        ) : null}
      </>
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
      <OsProvider>
        <SetupLayout main={main} aside={aside} below={trouble} />
      </OsProvider>
    </div>
  )
}
