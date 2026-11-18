import { useRef, useState } from 'react'
import { KindTile } from '../../patterns'
import { AppLink } from '../../patterns/AppLink'
import { Segmented } from '../../patterns/Segmented'
import type { HomeAgent, HomeApi, HomePage } from '../home/api'
import { CliSetup } from '../home/CliSetup'
import { ConnectGuide } from '../home/ConnectGuide'
import { MacosApp } from '../home/MacosApp'
import { selectionFor, otherTools, type ToolChoice } from './tools'
import { Troubleshooting } from './Troubleshooting'

export interface ConnectToolsProps {
  client: HomeApi
  data: HomePage
  brand: string
  brandShort: string
  tool: string | null
}

function ToolIcon({ agent }: { agent: HomeAgent }) {
  return agent.icon_url ? (
    <img src={agent.icon_url} alt="" className="tw:size-5" />
  ) : (
    <KindTile kind="app" size={20} />
  )
}

export function useMarkSeen(client: HomeApi) {
  const marked = useRef(false)
  return () => {
    if (marked.current) return
    marked.current = true
    void client.markUseAnywhere().catch(() => undefined)
  }
}

export function ConnectTools({ client, data, brand, brandShort, tool }: ConnectToolsProps) {
  const initial = selectionFor(tool, data.agents, data.mcp_connector_ui)
  const [choice, setChoice] = useState<ToolChoice>(initial.choice)
  const [other, setOther] = useState<string | null>(initial.other)
  const markSeen = useMarkSeen(client)
  const url = `${window.location.origin}/api/mcp/http`
  const others = otherTools(data.agents)
  const pickedOther = others.find((agent) => agent.id === other) ?? others[0]

  const pick = (next: string) => {
    if (!next) return
    setChoice(next as ToolChoice)
  }

  const markOnboarded = async () => {
    await client.setOnboarded(true, 'self_acknowledged')
    window.location.reload()
  }

  return (
    <div
      className="tw:flex tw:max-w-prose tw:flex-col tw:gap-6"
      onClickCapture={(event) => {
        if (event.target instanceof Element && event.target.closest('a, button')) markSeen()
      }}
    >
      {data.mcp_connector_ui ? (
        <div className="tw:w-fit tw:max-w-full tw:overflow-x-auto">
          <Segmented
            type="single"
            aria-label="Choose your AI tool"
            value={choice}
            onValueChange={pick}
          >
            <Segmented.Item value="claude">Claude</Segmented.Item>
            <Segmented.Item value="claude-code">Claude Code</Segmented.Item>
            {others.length > 0 ? <Segmented.Item value="other">Other tools</Segmented.Item> : null}
            <Segmented.Item value="terminal">Terminal (advanced)</Segmented.Item>
          </Segmented>
        </div>
      ) : null}
      {choice === 'claude' ? (
        <div className="tw:flex tw:flex-col tw:gap-6">
          <p className="tw:m-0 tw:max-w-prose tw:text-sm tw:text-muted-foreground">
            Recommended. Works in claude.ai and the Claude desktop app; connect once and it's in
            both.
          </p>
          <ConnectGuide agentId="claude" brand={brand} url={url} brandShort={brandShort} />
          <Troubleshooting brand={brand} topics={['permission', 'signin']} />
        </div>
      ) : null}
      {choice === 'claude-code' ? (
        <div className="tw:flex tw:flex-col tw:gap-6">
          <ConnectGuide agentId="claude-code" brand={brand} url={url} brandShort={brandShort} />
          <Troubleshooting brand={brand} topics={['signin']} />
        </div>
      ) : null}
      {choice === 'other' && pickedOther ? (
        <div className="tw:flex tw:flex-col tw:gap-6">
          <Segmented
            type="single"
            size="small"
            aria-label="Choose another tool"
            value={pickedOther.id}
            onValueChange={(value: string) => {
              if (!value) return
              setOther(value)
            }}
          >
            {others.map((agent) => (
              <Segmented.Item key={agent.id} value={agent.id}>
                <span className="tw:flex tw:items-center tw:gap-2">
                  <ToolIcon agent={agent} />
                  {agent.label}
                </span>
              </Segmented.Item>
            ))}
          </Segmented>
          <ConnectGuide
            key={pickedOther.id}
            agentId={pickedOther.id}
            brand={brand}
            url={url}
            brandShort={brandShort}
          />
          <Troubleshooting brand={brand} topics={['signin']} />
        </div>
      ) : null}
      {choice === 'terminal' ? (
        <div className="tw:flex tw:flex-col tw:gap-8">
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            For people who work with data from a terminal. Most people don't need this.
          </p>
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
      ) : null}
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Prefer the browser? <AppLink href="/dashboard">Go to Home</AppLink>
      </p>
    </div>
  )
}
