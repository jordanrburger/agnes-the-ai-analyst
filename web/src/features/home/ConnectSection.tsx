import { useEffect, useRef } from 'react'
import { UrlTabs } from '../../patterns'
import type { HomeApi, HomePage } from './api'
import { CliSetup } from './CliSetup'
import { MacosApp } from './MacosApp'
import { McpConnect } from './McpConnect'
import { SectionHead } from './parts'

export interface ConnectSectionProps {
  client: HomeApi
  data: HomePage
  brand: string
  brandShort: string
  initialTool: string | null
  deepLinked: boolean
  onMarkOnboarded: () => Promise<void>
}

export function ConnectSection({
  client,
  data,
  brand,
  brandShort,
  initialTool,
  deepLinked,
  onMarkOnboarded,
}: ConnectSectionProps) {
  const marked = useRef(false)
  const markSeen = () => {
    if (marked.current) return
    marked.current = true
    void client.markUseAnywhere().catch(() => undefined)
  }

  useEffect(() => {
    if (deepLinked) markSeen()
  })

  const cli = {
    id: 'cli',
    title: 'Terminal & data agent',
    content: (
      <div className="tw:flex tw:flex-col tw:gap-8 tw:pt-4">
        <CliSetup
          client={client}
          brandShort={brandShort}
          workspaceDir={data.workspace_dir}
          automode={data.automode}
          setupScript={data.setup_script}
          cliProfileName={data.cli_profile_name}
          onboarded={data.onboarded}
          onMarkOnboarded={onMarkOnboarded}
        />
        {data.macos_app_download ? (
          <MacosApp
            client={client}
            brandShort={brandShort}
            connectUrl={data.macos_app_connect_url}
          />
        ) : null}
      </div>
    ),
  }
  const mcp = {
    id: 'connect',
    title: 'Connect your AI tool',
    content: (
      <div className="tw:pt-4">
        <McpConnect
          key={initialTool ?? ''}
          brand={brand}
          brandShort={brandShort}
          agents={data.agents}
          initialTool={initialTool}
          onPick={markSeen}
        />
      </div>
    ),
  }

  return (
    <section className="tw:flex tw:flex-col tw:gap-4" onClickCapture={markSeen}>
      <SectionHead
        eyebrow="Set up"
        title="Set up your tools"
        lede={`Optional. Bring ${brandShort} into the AI tool you already use, or install the CLI to work with your data in a terminal.`}
      />
      <UrlTabs
        label="Choose how to set up"
        source={{ hash: true }}
        defaultTab={data.mcp_connector_ui ? 'connect' : 'cli'}
        keepMounted
        tabs={data.mcp_connector_ui ? [mcp, cli] : [cli]}
      />
    </section>
  )
}
