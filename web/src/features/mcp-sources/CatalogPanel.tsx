import { Button, ButtonInline } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { SidePanel } from '../../patterns'
import { CatalogBrowse, CUSTOM_MCP_HREF } from './CatalogBrowse'
import {
  CONNECT_FORM_ID,
  ConnectForm,
  GrantStep,
  OAUTH_MANUAL_FORM_ID,
  OAuthDone,
  OAuthManual,
  StepError,
  ToolCuration,
} from './ConnectSteps'
import type { McpSourcesApi } from './api'
import { useConnectFlow, type Notify } from './useConnectFlow'

export const CATALOG_QUERY_KEY = ['mcp-catalog'] as const
export const GROUPS_QUERY_KEY = ['mcp-connect-groups'] as const

export interface CatalogPanelProps {
  open: boolean
  onClose: () => void
  client: McpSourcesApi
  brand: string
  notify: Notify
  onChanged: () => Promise<unknown> | void
}

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`

function Actions({ children }: { children: ReactNode }) {
  return <div className="tw:flex tw:items-center tw:justify-end tw:gap-2">{children}</div>
}

export function CatalogPanel({
  open,
  onClose,
  client,
  brand,
  notify,
  onChanged,
}: CatalogPanelProps) {
  const flow = useConnectFlow({ client, notify, onChanged, onClose })
  const { phase } = flow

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

  let title = 'Connect an MCP server'
  let subtitle: string | undefined = 'Pick a server to connect, or add your own.'
  let body = (
    <CatalogBrowse
      entries={catalog.data}
      isPending={catalog.isPending}
      error={catalog.error}
      onConnect={flow.choose}
    />
  )
  let footer = (
    <div className="tw:flex tw:items-center tw:justify-between tw:gap-3">
      <span style={{ color: 'var(--ds-text-muted)', fontSize: 13 }}>Don't see yours?</span>
      <Button asChild variant="outline">
        <a href={CUSTOM_MCP_HREF}>Add a custom MCP server</a>
      </Button>
    </div>
  )

  if (phase.kind === 'form') {
    const { entry } = phase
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
    footer = (
      <Actions>
        {flow.hasSource ? (
          <Button type="button" variant="secondary" onClick={flow.dismiss}>
            {phase.failure ? 'Remove and close' : 'Cancel'}
          </Button>
        ) : (
          <Button type="button" variant="secondary" onClick={flow.dismiss}>
            Cancel
          </Button>
        )}
        <Button type="submit" form={CONNECT_FORM_ID} isLoading={flow.busy} disabled={flow.busy}>
          {flow.busy ? 'Connecting…' : 'Connect'}
        </Button>
      </Actions>
    )
  } else if (phase.kind === 'curation') {
    title = `${phase.entry.name}: choose tools`
    subtitle = `${plural(phase.tools.length, 'tool')} discovered. Turn on the ones agents and analysts should be able to call. Anything left off is never registered.`
    body = (
      <ToolCuration
        tools={phase.tools}
        selected={flow.selectedTools}
        onChange={flow.setSelectedTools}
      />
    )
    footer = (
      <>
        <Button
          type="button"
          isLoading={flow.busy}
          disabled={flow.busy}
          onClick={flow.registerTools}
        >
          {flow.busy ? 'Registering…' : 'Continue'}
        </Button>
        <Button type="button" variant="secondary" onClick={flow.dismiss}>
          Cancel
        </Button>
      </>
    )
  } else if (phase.kind === 'grant') {
    title = `${phase.entry.name} connected`
    subtitle = `${plural(phase.registered, 'tool')} registered. Who can use ${phase.entry.name}?`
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
        <Button type="button" variant="secondary" onClick={flow.skipGrant}>
          Skip for now
        </Button>
        <Button type="button" isLoading={flow.busy} disabled={flow.busy} onClick={flow.grant}>
          {flow.busy ? 'Granting…' : 'Grant access'}
        </Button>
      </Actions>
    )
  } else if (phase.kind === 'oauth-done') {
    title = `${phase.entry.name} registered`
    subtitle = undefined
    body = <OAuthDone entry={phase.entry} />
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
    footer = (
      <>
        <Button
          type="submit"
          form={OAUTH_MANUAL_FORM_ID}
          isLoading={flow.busy}
          disabled={flow.busy}
        >
          {flow.busy ? 'Saving…' : 'Save and continue'}
        </Button>
        <Button type="button" variant="secondary" onClick={flow.dismiss}>
          Remove and close
        </Button>
      </>
    )
  }

  return (
    <SidePanel
      open={open}
      onOpenChange={(next) => {
        if (!next) void flow.dismiss()
      }}
      title={title}
      subtitle={subtitle}
      footer={footer}
      size="wide"
    >
      <div className="tw:flex tw:flex-col tw:gap-3 tw:pb-4">
        <StepError message={flow.error} link={flow.errorLink} />
        {body}
      </div>
    </SidePanel>
  )
}
