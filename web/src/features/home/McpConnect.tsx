import { ButtonInline, RadioGroup } from '@keboola/design'
import { useState } from 'react'
import { CopyValue, KindTile, ListSearch, matchesAllTerms, StateView } from '../../patterns'
import { AppLink } from '../../patterns/AppLink'
import type { HomeAgent } from './api'
import { hasClaudeConnector } from '../connect/tools'
import { ConnectGuide } from './ConnectGuide'
import { useUrlSearchTerm } from '../../patterns/listState'

export interface McpConnectProps {
  brand: string
  brandShort?: string
  agents: HomeAgent[]
  initialTool: string | null
  onPick: () => void
}

export function McpConnect({ brand, brandShort, agents, initialTool, onPick }: McpConnectProps) {
  const url = `${window.location.origin}/api/mcp/http`
  const guided = agents.filter((agent) => agent.connect_guide)
  const guidedTool = (id: string | null) => guided.find((agent) => agent.id === id)?.id
  const [toolId, setToolId] = useState(() => guidedTool(initialTool) ?? guided[0]?.id)
  const { term: filter, setTerm: setFilter } = useUrlSearchTerm('tools_q')
  const shown = guided.filter((agent) => matchesAllTerms(agent.label, filter))
  const tool = guided.find((agent) => agent.id === toolId)

  return (
    <div className="tw:flex tw:flex-col tw:gap-6 tw:text-sm">
      <p className="tw:m-0 tw:max-w-prose tw:text-muted-foreground">
        Two steps: copy your connector URL, then follow the instructions for your tool. Each guide
        ends with a check you can run.
      </p>
      <div className="tw:flex tw:flex-col tw:gap-2">
        <h3 className="tw:m-0 tw:text-base tw:font-semibold tw:text-foreground">
          1. Copy your connector URL
        </h3>
        <CopyValue label="Connector URL" value={url} />
        <p className="tw:m-0 tw:text-muted-foreground">
          Keep this URL private. Anyone with it can try to connect to your {brand} workspace.
        </p>
      </div>
      <div className="tw:flex tw:flex-col tw:gap-3">
        <h3 className="tw:m-0 tw:text-base tw:font-semibold tw:text-foreground">
          2. Configure your AI tool
        </h3>
        <ListSearch
          count={guided.length}
          noun={{ one: 'tool', other: 'tools' }}
          value={filter}
          onChange={setFilter}
        />
        <RadioGroup
          aria-label="Choose your AI tool"
          variant="radio-block"
          value={toolId}
          onValueChange={(value: string) => {
            setToolId(value)
            onPick()
          }}
          className="tw:grid tw:grid-cols-2 tw:gap-2 tw:lg:grid-cols-4"
        >
          {shown.map((agent) => (
            <RadioGroup.Item key={agent.id} value={agent.id} aria-label={agent.label}>
              <span className="tw:flex tw:items-center tw:gap-2">
                {agent.icon_url ? (
                  <img src={agent.icon_url} alt="" className="tw:size-5" />
                ) : (
                  <KindTile kind="app" size={20} />
                )}
                {agent.label}
              </span>
            </RadioGroup.Item>
          ))}
        </RadioGroup>
        {shown.length === 0 ? (
          <StateView
            state="nothing_found"
            message={`No tool matches “${filter}”.`}
            action={<ButtonInline onClick={() => setFilter('')}>Clear search</ButtonInline>}
          />
        ) : null}
        {tool ? (
          <>
            <p className="tw:m-0 tw:text-muted-foreground" aria-live="polite">
              Guide for <strong className="tw:text-foreground">{tool.label}</strong>
              {shown.some((agent) => agent.id === tool.id) ? null : (
                <>
                  {' '}
                  (hidden by the search ·{' '}
                  <ButtonInline onClick={() => setFilter('')}>Clear search</ButtonInline>)
                </>
              )}
            </p>
            <ConnectGuide
              agentId={tool.id}
              brand={brand}
              brandShort={brandShort}
              url={url}
              claudeConnector={hasClaudeConnector(agents)}
            />
          </>
        ) : null}
      </div>
      <p className="tw:m-0">
        Client can't complete the browser sign-in?{' '}
        <AppLink href="/mcp-connect">Connect it with a token instead →</AppLink>
      </p>
    </div>
  )
}
