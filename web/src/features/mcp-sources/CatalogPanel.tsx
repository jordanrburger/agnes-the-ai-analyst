import { AppLink } from '../../patterns/AppLink'
import { Button, ButtonInline } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { PanelStepsIndicator, SidePanel } from '../../patterns'
import { CatalogBrowse, CUSTOM_MCP_HREF, INITIAL_BROWSE, type BrowseState } from './CatalogBrowse'
import {
  CONNECT_FORM_ID,
  ConnectForm,
  GrantStep,
  LeavingNotice,
  OAUTH_MANUAL_FORM_ID,
  OAuthDone,
  OAuthManual,
  ResultStep,
  StepError,
  ToolCuration,
} from './ConnectSteps'
import type { McpSourcesApi } from './api'
import { useConnectFlow, type ConnectPhase, type Notify } from './useConnectFlow'
import type { MCPSource } from './types'
import { pluralize } from '../../patterns/pluralize'

export const CATALOG_QUERY_KEY = ['mcp-catalog'] as const
export const GROUPS_QUERY_KEY = ['mcp-connect-groups'] as const

export interface CatalogPanelProps {
  open: boolean
  onClose: () => void
  client: McpSourcesApi
  brand: string
  sources: MCPSource[] | undefined
  notify: Notify
  onChanged: () => Promise<unknown> | void
}

const SERVER_STEPS = ['Connect', 'Choose tools', 'Who can use it', 'Done'] as const
const OAUTH_STEPS = ['Connect', 'Client details', 'Sign-in ready'] as const

interface Progress {
  steps: readonly string[]
  current: number
  skipped?: number[]
}

function progressOf(phase: ConnectPhase): Progress | null {
  switch (phase.kind) {
    case 'browse':
      return null
    case 'form':
      return { steps: phase.entry.auth_type === 'oauth' ? OAUTH_STEPS : SERVER_STEPS, current: 0 }
    case 'curation':
      return { steps: SERVER_STEPS, current: 1 }
    case 'grant':
      return { steps: SERVER_STEPS, current: 2 }
    case 'result':
      return {
        steps: SERVER_STEPS,
        current: SERVER_STEPS.length - 1,
        skipped: [...(phase.toolsRegistered ? [] : [1]), ...(phase.accessGranted ? [] : [2])],
      }
    case 'oauth-manual':
      return { steps: OAUTH_STEPS, current: 1 }
    case 'oauth-done':
      return { steps: OAUTH_STEPS, current: OAUTH_STEPS.length - 1 }
  }
}

function Actions({ children }: { children: ReactNode }) {
  return <div className="tw:flex tw:items-center tw:justify-end tw:gap-2">{children}</div>
}

export function CatalogPanel({
  open,
  onClose,
  client,
  brand,
  sources,
  notify,
  onChanged,
}: CatalogPanelProps) {
  const flow = useConnectFlow({ client, brand, notify, onChanged, onClose })
  const { phase } = flow
  const [browse, setBrowse] = useState<BrowseState>(INITIAL_BROWSE)
  const bodyRef = useRef<HTMLDivElement>(null)
  const wasOpen = useRef(open)
  const lastKind = useRef(phase.kind)
  const lastView = useRef<{
    title: string
    subtitle: string | undefined
    footer: ReactNode
    content: ReactNode
  } | null>(null)

  const catalog = useQuery({
    queryKey: CATALOG_QUERY_KEY,
    queryFn: client.catalog,
    enabled: open,
  })
  const groups = useQuery({
    queryKey: GROUPS_QUERY_KEY,
    queryFn: client.groups,
    enabled: open && phase.kind === 'grant',
  })

  const { settle } = flow
  useEffect(() => {
    if (wasOpen.current && !open) void settle()
    wasOpen.current = open
  }, [open, settle])

  useEffect(() => {
    if (lastKind.current === phase.kind) return
    lastKind.current = phase.kind
    const body = bodyRef.current
    if (body && !body.contains(document.activeElement)) body.focus({ preventScroll: true })
  }, [phase.kind])

  let title = 'Connect an MCP server'
  let subtitle: string | undefined = 'Pick a server to connect, or add your own.'
  let body: ReactNode = (
    <CatalogBrowse
      entries={catalog.data}
      sources={sources}
      isPending={catalog.isPending}
      error={catalog.error}
      browse={browse}
      onBrowseChange={setBrowse}
      onConnect={flow.choose}
      onRetry={() => void catalog.refetch()}
    />
  )
  let footer: ReactNode = (
    <div className="tw:flex tw:items-center tw:justify-between tw:gap-3">
      <span style={{ color: 'var(--ds-text-muted)', fontSize: 13 }}>Don't see yours?</span>
      <Button asChild variant="secondary">
        <AppLink href={CUSTOM_MCP_HREF}>Add a custom MCP server</AppLink>
      </Button>
    </div>
  )

  if (phase.kind === 'form') {
    const { entry } = phase
    const oauth = entry.auth_type === 'oauth'
    title = `Connect ${entry.name}`
    subtitle = undefined
    body = (
      <>
        {!flow.hasSource && (
          <div>
            <ButtonInline type="button" onClick={flow.backToCatalog}>
              ← All servers
            </ButtonInline>
          </div>
        )}
        <ConnectForm entry={entry} brand={brand} onSubmit={flow.submit} />
      </>
    )
    footer = flow.leaving ? null : (
      <Actions>
        <Button
          type="button"
          variant={flow.hasSource ? 'danger' : 'invisible'}
          disabled={flow.busy}
          onClick={flow.discard}
        >
          {flow.hasSource ? 'Remove and close' : 'Cancel'}
        </Button>
        <Button type="submit" form={CONNECT_FORM_ID} isLoading={flow.busy} disabled={flow.busy}>
          {oauth
            ? flow.busy
              ? 'Setting up…'
              : 'Set up sign-in'
            : flow.busy
              ? 'Connecting…'
              : 'Connect'}
        </Button>
      </Actions>
    )
  } else if (phase.kind === 'curation') {
    title = `${phase.entry.name}: choose tools`
    subtitle = `${pluralize(phase.tools.length, 'tool')} discovered. Turn on the ones agents and analysts should be able to call. Anything left off is never registered.`
    body = (
      <ToolCuration
        tools={phase.tools}
        selected={flow.selectedTools}
        onChange={flow.setSelectedTools}
      />
    )
    footer = (
      <Actions>
        <Button type="button" variant="secondary" disabled={flow.busy} onClick={flow.dismiss}>
          Finish later
        </Button>
        <Button
          type="button"
          isLoading={flow.busy}
          disabled={flow.busy}
          onClick={flow.registerTools}
        >
          {flow.busy ? (flow.progress ?? 'Registering…') : 'Continue'}
        </Button>
      </Actions>
    )
  } else if (phase.kind === 'grant') {
    title = `${phase.entry.name}: who can use it?`
    subtitle = `${pluralize(phase.registered, 'tool')} registered. Pick the groups that may call ${phase.entry.name}.`
    body = (
      <GrantStep
        entry={phase.entry}
        groups={groups.data}
        isPending={groups.isPending}
        failed={groups.isError}
        selected={flow.selectedGroups}
        onChange={flow.setSelectedGroups}
      />
    )
    footer = (
      <Actions>
        <Button type="button" variant="secondary" disabled={flow.busy} onClick={flow.skipGrant}>
          Skip for now
        </Button>
        <Button type="button" isLoading={flow.busy} disabled={flow.busy} onClick={flow.grant}>
          {flow.busy ? 'Granting…' : 'Grant access'}
        </Button>
      </Actions>
    )
  } else if (phase.kind === 'oauth-done') {
    title = `${phase.entry.name} is set up`
    subtitle = undefined
    body = <OAuthDone entry={phase.entry} signInRedirectUri={phase.signInRedirectUri} />
    footer = (
      <Actions>
        <Button type="button" variant="secondary" onClick={flow.doneForNow}>
          Done for now
        </Button>
        <Button type="button" onClick={flow.connectOwnAccount}>
          Connect your account
        </Button>
      </Actions>
    )
  } else if (phase.kind === 'oauth-manual') {
    title = `${phase.entry.name}: enter OAuth client details`
    subtitle = undefined
    body = <OAuthManual entry={phase.entry} detail={phase.detail} onSave={flow.saveManualClient} />
    footer = flow.leaving ? null : (
      <Actions>
        <Button type="button" variant="danger" disabled={flow.busy} onClick={flow.discard}>
          Remove and close
        </Button>
        <Button
          type="submit"
          form={OAUTH_MANUAL_FORM_ID}
          isLoading={flow.busy}
          disabled={flow.busy}
        >
          {flow.busy ? 'Saving…' : 'Save and continue'}
        </Button>
      </Actions>
    )
  } else if (phase.kind === 'result') {
    title = phase.title
    subtitle = undefined
    body = <ResultStep entry={phase.entry} lines={phase.lines} />
    footer = (
      <Actions>
        <Button asChild variant="secondary">
          <AppLink href={`/admin/mcp-sources/${encodeURIComponent(phase.sourceId)}`}>
            Open {phase.entry.name}
          </AppLink>
        </Button>
        <Button type="button" onClick={flow.dismiss}>
          Done
        </Button>
      </Actions>
    )
  }

  if (flow.leaving && flow.abandonable && phase.kind !== 'browse') {
    footer = (
      <Actions>
        <Button type="button" variant="invisible" onClick={flow.keepEditing}>
          Keep editing
        </Button>
        <Button type="button" variant="danger" onClick={flow.discard}>
          Remove and close
        </Button>
      </Actions>
    )
  }

  const progress = progressOf(phase)
  const view = {
    title,
    subtitle,
    footer,
    content: (
      <div ref={bodyRef} tabIndex={-1} className="tw:flex tw:flex-col tw:gap-3 tw:pb-4">
        {progress && (
          <PanelStepsIndicator
            label="Setup progress"
            steps={progress.steps}
            current={progress.current}
            skipped={progress.skipped}
          />
        )}
        {flow.leaving && flow.abandonable && phase.kind !== 'browse' && (
          <LeavingNotice name={phase.entry.name} />
        )}
        {!(flow.leaving && flow.abandonable) && (
          <StepError message={flow.error} link={flow.errorLink} />
        )}
        {body}
      </div>
    ),
  }
  if (open) lastView.current = view
  const shown = lastView.current ?? view

  return (
    <SidePanel
      open={open}
      onOpenChange={(next) => {
        if (!next) void flow.dismiss()
      }}
      title={shown.title}
      subtitle={shown.subtitle}
      footer={shown.footer}
      size="wide"
    >
      {shown.content}
    </SidePanel>
  )
}
