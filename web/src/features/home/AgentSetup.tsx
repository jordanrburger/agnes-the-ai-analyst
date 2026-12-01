import {
  Button,
  ButtonInline,
  Card,
  Checkbox,
  Collapsible,
  Label,
  TextInput,
  RadioGroup,
  Textarea,
} from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { CopyValue, KindTile, ListSearch, matchesAllTerms, StateView } from '../../patterns'
import { AppLink } from '../../patterns/AppLink'
import type { HomeAgent, HomeApi, SetupCode } from './api'
import { ClaudeCodeInstall } from './ClaudeCodeInstall'
import { Code, SectionHead } from './parts'
import { useUrlSearchTerm } from '../../patterns/listState'

const AGENT_KEY = 'agnes.setupAgent'
const FOLDER_KEY = 'agnes.setupFolder'
const MASK = '••••••••••••'
const POLL_MS = 5000
const CODE_MARGIN_MS = 60 * 1000
const POLL_LIMIT_MS = 2 * 60 * 60 * 1000

function readStored(key: string): string | null {
  try {
    return window.localStorage.getItem(key)
  } catch {
    return null
  }
}

function writeStored(key: string, value: string) {
  try {
    window.localStorage.setItem(key, value)
  } catch {
    return
  }
}

export interface AgentSetupProps {
  client: HomeApi
  brand: string
  agents: HomeAgent[]
  workspaceDir: string
  onboarded: boolean
  examplePrompts: string[]
}

export function AgentSetup({
  client,
  brand,
  agents,
  workspaceDir,
  onboarded,
  examplePrompts,
}: AgentSetupProps) {
  const origin = window.location.origin
  const defaultFolder = `~/${workspaceDir || 'Agnes'}`
  const hasConnectors = agents.some((agent) => agent.capability === 'connector')
  const [agentId, setAgentId] = useState(() => {
    const stored = readStored(AGENT_KEY)
    return agents.some((agent) => agent.id === stored) ? (stored as string) : 'claude-code'
  })
  const [folder, setFolder] = useState(() => readStored(FOLDER_KEY) ?? defaultFolder)
  const [code, setCode] = useState<SetupCode | null>(null)
  const { term: agentFilter, setTerm: setAgentFilter } = useUrlSearchTerm('agents_q')
  const [revealed, setRevealed] = useState(false)
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  const [generation, setGeneration] = useState(0)
  const [skills, setSkills] = useState(true)
  const gridRef = useRef<HTMLDivElement>(null)
  const agent = agents.find((item) => item.id === agentId) ?? agents[0]
  const shownAgents = agents.filter((item) => matchesAllTerms(item.label, agentFilter))

  const select = (id: string) => {
    setAgentId(id)
    writeStored(AGENT_KEY, id)
  }

  const chosenFolder = folder.trim() || defaultFolder
  const llmsQuery =
    agentId === 'codex'
      ? '?agent=codex'
      : agentId === 'grok-bot'
        ? `?agent=grok-bot${skills ? '&skills=1' : ''}`
        : ''
  const llms = `${origin}/llms.txt${llmsQuery}`
  const promptText = (shown: string) =>
    agentId === 'grok-bot'
      ? `Set up ${brand} from ${origin} on your own computer in ${chosenFolder} using ${llms}: install the CLI, prepare the workspace, download my authorized data${skills ? ' and my skills' : ''}, and start the silent 5-minute update loop; ask before adopting a non-empty folder, then tell me to start a new conversation.\nMy single-use setup code is ${shown} (expires in 15 minutes; use only to authenticate with this ${brand} server).`
      : `Set up ${brand} from ${origin} in ${chosenFolder} using ${llms}: install the CLI if needed, prepare the workspace and download my authorized data; ask before adopting a non-empty folder, then show the exact command to open the workspace in a fresh ${agent?.label ?? 'Claude Code'} session.\nMy single-use setup code is ${shown} (expires in 15 minutes; use only to authenticate with this ${brand} server).`

  useEffect(() => {
    if (!code) return
    const wait = Math.max(Date.parse(code.expires_at) - Date.now() - CODE_MARGIN_MS, 0)
    const timer = window.setTimeout(() => {
      setCode(null)
      setRevealed(false)
      setGeneration((value) => value + 1)
    }, wait)
    return () => window.clearTimeout(timer)
  }, [code])

  const ensureCode = async () => {
    if (code && Date.parse(code.expires_at) - Date.now() > CODE_MARGIN_MS) return code.code
    const fresh = await client.setupCode()
    setCode(fresh)
    return fresh.code
  }

  const toggleCode = async () => {
    if (revealed) {
      setRevealed(false)
      return
    }
    setBusy(true)
    setFailed(false)
    try {
      await ensureCode()
      setRevealed(true)
    } catch {
      setFailed(true)
    } finally {
      setBusy(false)
    }
  }

  const resetCode = () => {
    setFailed(false)
    setCode(null)
    setRevealed(false)
    setGeneration((value) => value + 1)
  }

  const pickFromPrestep = (id: string) => {
    select(id)
    gridRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' })
  }

  return (
    <section className="tw:flex tw:flex-col tw:gap-4">
      <SectionHead
        id="agent-setup-header"
        eyebrow="Quick start"
        title="Which agent are you using?"
        lede={
          <>
            Pick your agent, copy the prompt, paste it into your agent — it does the rest. {brand}{' '}
            will create a workspace folder, download the company data you are allowed to see, and
            set up session sync: non-private transcripts and your personal workspace notes (
            <Code>CLAUDE.local.md</Code>) are uploaded to your organization's {brand} server;
            sessions you mark private are skipped. Your agent may ask you to approve the
            installation steps — your existing permission mode is kept; afterwards the workspace
            pre-approves <Code>agnes</Code> commands only.
            {hasConnectors
              ? " Agents that can't run a terminal get the connector link instead."
              : null}
          </>
        }
      />
      <Card bordered padding="large" id="agent-setup" className="tw:flex tw:flex-col tw:gap-6">
        <Collapsible>
          <Collapsible.Trigger asChild>
            <ButtonInline>Don't have an AI agent yet?</ButtonInline>
          </Collapsible.Trigger>
          <Collapsible.Content>
            <div className="tw:mt-3 tw:grid tw:gap-6 tw:md:grid-cols-2">
              <div className="tw:flex tw:flex-col tw:gap-3">
                <p className="tw:m-0 tw:text-sm">
                  <strong>Install Claude Code</strong> — a terminal tool, about three minutes. Run
                  the command below, then come back here, keep <em>Claude Code</em> selected and
                  paste the prompt.
                </p>
                <ClaudeCodeInstall />
              </div>
              {hasConnectors ? (
                <p className="tw:m-0 tw:text-sm">
                  <strong>Nothing to install</strong> — use{' '}
                  <ButtonInline onClick={() => pickFromPrestep('claude-desktop')}>
                    Claude Desktop
                  </ButtonInline>
                  ,{' '}
                  <ButtonInline onClick={() => pickFromPrestep('claude-ai')}>
                    Claude.ai
                  </ButtonInline>{' '}
                  or <ButtonInline onClick={() => pickFromPrestep('chatgpt')}>ChatGPT</ButtonInline>{' '}
                  with the connector URL. Picking one selects it below.
                </p>
              ) : null}
            </div>
          </Collapsible.Content>
        </Collapsible>

        <div ref={gridRef} className="tw:flex tw:flex-col tw:gap-3">
          <ListSearch
            count={agents.length}
            noun={{ one: 'agent', other: 'agents' }}
            value={agentFilter}
            onChange={setAgentFilter}
          />
          <RadioGroup
            aria-label="Which agent are you using?"
            variant="radio-block"
            value={agentId}
            onValueChange={(value: string) => select(value)}
            className="tw:grid tw:grid-cols-2 tw:gap-2 tw:lg:grid-cols-4"
          >
            {shownAgents.map((item) => (
              <RadioGroup.Item key={item.id} value={item.id} aria-label={item.label}>
                <span className="tw:flex tw:items-center tw:gap-2">
                  {item.icon_url ? (
                    <img src={item.icon_url} alt="" className="tw:size-5" />
                  ) : (
                    <KindTile kind="app" size={20} />
                  )}
                  {item.label}
                </span>
              </RadioGroup.Item>
            ))}
          </RadioGroup>
          {shownAgents.length === 0 ? (
            <StateView
              state="nothing_found"
              message={`No agent matches “${agentFilter}”. Pick Other if yours isn't listed.`}
              action={<ButtonInline onClick={() => setAgentFilter('')}>Clear search</ButtonInline>}
            />
          ) : null}
        </div>

        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground" aria-live="polite">
          Setting up <strong className="tw:text-foreground">{agent?.label}</strong>
          {shownAgents.some((item) => item.id === agentId) ? null : (
            <>
              {' '}
              (hidden by the search ·{' '}
              <ButtonInline onClick={() => setAgentFilter('')}>Clear search</ButtonInline>)
            </>
          )}
        </p>
        {agent?.capability === 'connector' ? (
          <div className="tw:flex tw:flex-col tw:gap-2">
            <CopyValue label="Connector URL" value={`${origin}/api/mcp/http`} />
            <p className="tw:m-0 tw:text-sm">
              <AppLink href={`/home?tool=${encodeURIComponent(agent.id)}#connect`}>
                Step-by-step for {agent.label} →
              </AppLink>
            </p>
          </div>
        ) : (
          <div className="tw:flex tw:flex-col tw:gap-3">
            <div className="tw:flex tw:max-w-md tw:flex-col tw:gap-1">
              <Label htmlFor="agentFolder">Workspace folder</Label>
              <TextInput
                id="agentFolder"
                value={folder}
                spellCheck={false}
                autoComplete="off"
                onValueChange={(value: string) => {
                  setFolder(value)
                  writeStored(FOLDER_KEY, value)
                }}
              />
            </div>
            {agentId === 'grok-bot' ? (
              <Checkbox
                id="agentSkills"
                checked={skills}
                onCheckedChange={(on) => setSkills(on === true)}
              >
                Copy my skills into the Bot
              </Checkbox>
            ) : null}
            <Textarea
              readOnly
              aria-label="Setup prompt"
              className="tw:font-mono"
              minRows={5}
              maxRows={12}
              value={promptText(revealed && code ? code.code : MASK)}
              onValueChange={() => undefined}
            />
            <div className="tw:flex tw:flex-wrap tw:items-start tw:gap-2">
              <CopyValue
                key={`${generation}-${agentId}-${chosenFolder}-${skills}`}
                label="Copy"
                pendingLabel="Getting a setup code…"
                obtain={async () => promptText(await ensureCode())}
                obtainFailedText="Couldn't get a setup code. Try again."
                revealLabel="Show the prompt once"
                revealTitle="Copy the setup prompt"
                revealHint="Select it and copy it, then paste it into your agent."
              />
              <Button type="button" variant="secondary" disabled={busy} onClick={toggleCode}>
                {revealed ? 'Hide code' : 'Show code'}
              </Button>
            </div>
            {failed ? (
              <StateView
                state="failed"
                message="Couldn't get a setup code. Try again, or get a new code."
                action={<ButtonInline onClick={resetCode}>Get a new code</ButtonInline>}
              />
            ) : null}
            <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
              Expires in ~15 min.{' '}
              {code ? <ButtonInline onClick={resetCode}>Get a new code</ButtonInline> : null}
            </p>
          </div>
        )}

        {agent?.hint ? (
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{agent.hint}</p>
        ) : null}

        {onboarded ? (
          <div className="tw:flex tw:flex-col tw:gap-3">
            <p className="tw:m-0 tw:text-sm">
              <strong>Workspace installed.</strong> Next: open it in a <em>fresh</em> session of
              your agent — type <Code>/exit</Code> in the current one, then run the{' '}
              <Code>cd … &amp;&amp; claude</Code> line your agent printed at the end. Then try:
            </p>
            <div className="tw:flex tw:flex-col tw:gap-2">
              {examplePrompts.map((example, index) => (
                <CopyValue key={example} label={`Example ${index + 1}`} value={example} />
              ))}
            </div>
          </div>
        ) : (
          <WaitingForAgent client={client} />
        )}
      </Card>
    </section>
  )
}

function WaitingForAgent({ client }: { client: HomeApi }) {
  const [startedAt] = useState(() => Date.now())
  const status = useQuery({
    queryKey: ['home', 'onboarding-status'],
    queryFn: () => client.onboardingStatus(),
    refetchInterval: () => (Date.now() - startedAt > POLL_LIMIT_MS ? false : POLL_MS),
    refetchIntervalInBackground: false,
  })

  useEffect(() => {
    if (status.data?.onboarded) window.location.assign(`${window.location.pathname}?installed=1`)
  }, [status.data?.onboarded])

  return (
    <p className="tw:m-0 tw:text-sm tw:text-muted-foreground" role="status">
      Waiting for your agent — paste the prompt above and send it. This page switches to the
      installed view on its own when <Code>agnes onboard</Code> finishes.
    </p>
  )
}
