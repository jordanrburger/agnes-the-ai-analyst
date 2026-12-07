import { isDocumentSource } from './documentSources'
import { DocumentReaderAccess } from './DocumentReaderAccess'
import { DocumentScopeSummary } from './DocumentSourceFields'
import { Button, ButtonInline, Switch } from '@keboola/design'
import type { ReactNode } from 'react'
import {
  AppLink,
  FactList,
  Note,
  SidePanelSection,
  StateView,
  Timestamp,
  type Fact,
} from '../../patterns'
import { ENFORCEMENT_MODES, connectionMode } from './bigquery'
import { CollectionSyncDetail } from './CollectionSyncDetail'
import { sourcePipeline } from './model'
import { storedAuth } from './snowflake'
import { addTablesHref, configOf, type SourceActions } from './SourceActions'
import type { ApiClient } from '../../api/client'
import type { AdminDataSourcesClient } from './api'
import { SharePointAccess } from './SharePointAccess'
import { SharePointLegacy } from './SharePointLegacy'
import { SharePointOps } from './SharePointOps'
import { SharePointSettings } from './SharePointSettings'
import { hasSpIdentity } from './sharepoint'
import type { DataSource, SourceConnection } from './types'
import { humanError } from '../../api/errorMessages'
import { currentBrand, useBrand } from '../../brand'

const count = (n: number | undefined) => String(n ?? 0)

const enforcementMeaning = (brand: string) => ({
  service: `Every query runs as the connection’s service identity; ${brand} grants decide who sees which table.`,
  passthrough: 'Every query runs as the person asking, with their own BigQuery permissions.',
})

const PASSTHROUGH_PREREQUISITES =
  'Passthrough needs three things: every user connects their Google account (on their profile, or by signing in with Google); every user holds roles/bigquery.jobUser on the billing project plus read access to the data in BigQuery; and no materialized (saved-query) BigQuery tables on this connection.'

const PIPELINE_HREF: Record<string, string> = {
  'Cost guard': '/admin/server-config',
  Sync: '/admin/sync',
  Webhook: '/admin/sync',
  Freshness: '/admin/sync',
  'Semantic layer': '/admin/semantic-layer',
  Feeds: '/admin/data-packages',
}

function withActions(value: ReactNode, ...actions: (ReactNode | false)[]): ReactNode {
  const shown = actions.filter(Boolean)
  if (shown.length === 0) return value
  return (
    <>
      {value}
      {shown.map((action, i) => (
        <span key={i}> · {action}</span>
      ))}
    </>
  )
}

function tableFacts(s: DataSource): Fact[] {
  const t = s.tables
  return [
    { label: 'Registered', value: count(t?.count) },
    { label: 'Distributable', value: count(t?.distributable) },
    {
      label: 'Not in a package',
      value: count(t?.unpackaged),
      tone: t?.unpackaged ? 'warn' : undefined,
    },
    { label: 'Unlinked', value: count(t?.unlinked) },
  ]
}

function feedFacts(s: DataSource): Fact[] {
  const f = s.feeds
  return [
    { label: 'Packages', value: count(f?.packages) },
    { label: 'Groups', value: count(f?.groups) },
    { label: 'People', value: f?.people === -1 ? 'Everyone' : count(f?.people) },
  ]
}

function pipelineFacts(s: DataSource, actions: SourceActions): Fact[] {
  return sourcePipeline(s).map((f) => {
    const title = typeof f.hint === 'string' ? f.hint : undefined
    if (f.label === 'Tables') {
      const addHref = addTablesHref(s)
      const empty = !s.tables?.count && !s.tables?.unlinked
      return {
        label: f.label,
        title,
        value: empty ? (
          addHref ? (
            <AppLink href={addHref}>Add the first tables</AppLink>
          ) : (
            f.value
          )
        ) : (
          <AppLink href="/admin/tables">{f.value}</AppLink>
        ),
      }
    }
    if (f.label === 'Semantic layer' && !s.semantic?.token && !s.derived)
      return {
        label: f.label,
        title,
        value: withActions(
          f.value,
          <ButtonInline onClick={() => actions.setToken('master')}>Set token</ButtonInline>,
        ),
      }
    const href = PIPELINE_HREF[f.label]
    return {
      label: f.label,
      title,
      value: href ? <AppLink href={href}>{f.value}</AppLink> : f.value,
    }
  })
}

function connectionFacts(s: DataSource, c: SourceConnection, actions: SourceActions): Fact[] {
  const keboola = s.source_type === 'keboola'
  const config = configOf(c)
  const projectId = config.project_id
  const facts: Fact[] = [
    {
      label: 'Name',
      value: withActions(c.name, <ButtonInline onClick={actions.rename}>Rename</ButtonInline>),
    },
  ]
  if (s.source_type === 'google_drive' || s.source_type === 'confluence_service') {
    facts.push({
      label: s.source_type === 'google_drive' ? 'Service account key' : 'Service account token',
      value: c.has_secret ? 'Stored in the vault' : 'Storage could not be confirmed.',
      tone: c.has_secret ? undefined : 'warn',
    })
    facts.push({ label: 'Created', value: <Timestamp value={c.created_at ?? null} /> })
    if (c.created_by) facts.push({ label: 'Created by', value: c.created_by })
    return facts
  }
  if (s.source_type === 'bigquery') {
    const mode = connectionMode(c)
    const meaning = enforcementMeaning(currentBrand().full)
    facts.push({
      label: 'Enforcement',
      title:
        mode === 'passthrough'
          ? `${meaning[mode]} ${PASSTHROUGH_PREREQUISITES}`
          : `${meaning[mode]} To switch to Passthrough: ${PASSTHROUGH_PREREQUISITES.replace('Passthrough needs three things: ', '')}`,
      value: ENFORCEMENT_MODES.find((m) => m.value === mode)?.label,
      edit: {
        kind: 'menu',
        options: ENFORCEMENT_MODES.map((m) => ({ value: m.value, label: m.label })),
        current: mode,
        onChange: (next) => {
          if (next !== mode) actions.setEnforcement(next as typeof mode)
        },
      },
    })
  } else if (s.source_type === 'snowflake' && storedAuth(c) === 'key_pair') {
    facts.push({
      label: 'Private key',
      value: withActions(
        c.has_secret ? 'Stored in the vault' : 'Not stored',
        c.is_default && (
          <AppLink href="/admin/data-sources?add=snowflake">Change in the Snowflake setup</AppLink>
        ),
      ),
    })
  } else if (s.source_type !== 'sharepoint') {
    facts.push({
      label: 'Storage token',
      value: withActions(
        c.has_secret
          ? 'Stored in the vault'
          : c.token_env
            ? `Environment variable ${c.token_env}`
            : 'Not set',
        <ButtonInline onClick={() => actions.setToken('storage')}>
          {c.has_secret ? 'Rotate' : 'Set token'}
        </ButtonInline>,
      ),
    })
  }
  if (keboola)
    facts.push({
      label: 'Semantic-layer token',
      title:
        'Keboola calls this the project’s master (owner) token — required only for the semantic layer’s metrics and glossary.',
      value: withActions(
        c.has_master_secret ? 'Set' : 'Not set',
        <ButtonInline onClick={() => actions.setToken('master')}>
          {c.has_master_secret ? 'Rotate' : 'Set token'}
        </ButtonInline>,
        c.has_master_secret && <ButtonInline onClick={actions.removeMaster}>Remove</ButtonInline>,
      ),
    })
  if (projectId !== undefined && projectId !== null && projectId !== '')
    facts.push({
      label: 'Bound to project',
      title:
        'The connection is locked to the first project it verified against, so a token for a different project on the same stack is refused.',
      value: withActions(
        `${typeof config.project_name === 'string' && config.project_name ? config.project_name : 'unnamed'} · ${String(projectId)}`,
        <ButtonInline onClick={actions.unbind}>Unbind</ButtonInline>,
      ),
    })
  facts.push({
    label: 'Default connection',
    title: 'The project the CLI and the sync use when nobody names one',
    value: c.is_default
      ? 'Yes'
      : withActions(
          'No',
          keboola && <ButtonInline onClick={actions.makeDefault}>Make default</ButtonInline>,
        ),
  })
  facts.push({ label: 'Created', value: <Timestamp value={c.created_at ?? null} /> })
  if (c.created_by) facts.push({ label: 'Created by', value: c.created_by })
  return facts
}

function ChatTools({
  connection,
  actions,
}: {
  connection: SourceConnection
  actions: SourceActions
}) {
  const on = connection.has_chat_tools
  return (
    <SidePanelSection
      title="Chat tools"
      description={
        on
          ? 'Tools are registered but reach nobody until they are granted to a group.'
          : 'Give the chat agent this project’s own Keboola tools. The first run downloads the server, so it can take a minute.'
      }
      end={
        <Switch
          aria-label="Chat tools"
          checked={on}
          disabled={actions.busy}
          onCheckedChange={(next) => (next ? actions.chatToolsOn(false) : actions.chatToolsOff())}
        />
      }
    >
      {on && (
        <FactList
          layout="properties"
          label="Chat tools"
          facts={[
            {
              label: 'Reach',
              value: withActions(
                'Granted per group',
                connection.chat_tools_source_id && (
                  <ButtonInline onClick={actions.grantChatTools}>Grant to groups</ButtonInline>
                ),
                <AppLink href="/admin/mcp-sources">MCP sources</AppLink>,
              ),
            },
            {
              label: 'Token',
              value: withActions(
                'Copied from the storage token',
                <ButtonInline onClick={() => actions.chatToolsOn(true)}>Re-sync</ButtonInline>,
              ),
            },
          ]}
        />
      )}
    </SidePanelSection>
  )
}

function DerivedSection({ source, actions }: { source: DataSource; actions: SourceActions }) {
  const brand = useBrand()
  return (
    <SidePanelSection
      title="Managed in"
      description={`${source.name} keeps no stored connection — its credentials and settings live in ${source.settings_label || 'Settings'}. Its tables are registered against the connector, not a stored connection.`}
      end={
        source.keboola_import ? (
          <Button
            type="button"
            variant="secondary"
            size="small"
            disabled={actions.busy}
            onClick={actions.importKeboola}
          >
            Import as managed connection
          </Button>
        ) : undefined
      }
    >
      <FactList
        layout="properties"
        label="Managed in"
        facts={[
          {
            label: 'Settings',
            value: (
              <AppLink href={source.settings_href || '/admin'}>
                {source.settings_label || 'Settings'}
              </AppLink>
            ),
          },
          ...(source.source_type === 'bigquery'
            ? [
                {
                  label: 'Enforcement',
                  value: withActions(
                    `Service: ${enforcementMeaning(brand.full).service}`,
                    <AppLink href="/admin/data-sources?add=bigquery">
                      Store a connection to change it
                    </AppLink>,
                  ),
                },
              ]
            : []),
        ]}
      />
    </SidePanelSection>
  )
}

export function SourceDetail({
  source,
  actions,
  client,
  api,
}: {
  source: DataSource
  actions: SourceActions
  client: AdminDataSourcesClient
  api: ApiClient
}) {
  const next = source.feeds?.next
  const connection = actions.connection
  if (isDocumentSource(source.source_type))
    return (
      <>
        <SidePanelSection title="Document source settings">
          {connection ? (
            <DocumentScopeSummary
              kind={source.source_type}
              sourceId={connection.id}
              config={configOf(connection)}
              client={client}
            />
          ) : (
            <StateView
              action={
                actions.connectionState.isError ? (
                  <ButtonInline onClick={actions.connectionState.retry}>Try again</ButtonInline>
                ) : undefined
              }
              state={actions.connectionState.isError ? 'failed' : 'loading'}
              message={
                actions.connectionState.isError
                  ? 'Could not load the connection.'
                  : 'Loading connection settings…'
              }
            />
          )}
        </SidePanelSection>
        <DocumentReaderAccess
          key={source.id}
          kind={source.source_type}
          connectionId={source.id}
          client={client}
          api={api}
        />
      </>
    )
  const collectionSync =
    (source.source_type === 'google_drive' || source.source_type === 'confluence_service') &&
    !source.derived
  return (
    <>
      {actions.mismatch && (
        <Note
          tone="warn"
          heading="The tokens point at different projects"
          actions={[
            { label: 'Replace storage token', onClick: () => actions.setToken('storage') },
            { label: 'Replace semantic-layer token', onClick: () => actions.setToken('master') },
          ]}
        >
          {actions.mismatch}
        </Note>
      )}
      {next && (
        <SidePanelSection title="Next step" description={next.text}>
          <AppLink href={next.href}>{next.cta}</AppLink>
        </SidePanelSection>
      )}
      {source.source_type === 'sharepoint' &&
        !source.derived &&
        connection &&
        !hasSpIdentity(connection) && (
          <SidePanelSection
            title="Folders and sharing"
            description="Waiting for the tenant ID and client ID from the client's IT. Folders, sharing and crawls open once they are entered."
          >
            <AppLink
              href={`/admin/data-sources?source=${encodeURIComponent(source.id)}&sharepoint=${encodeURIComponent(source.id)}&sp=connect`}
            >
              Enter the tenant and client ID
            </AppLink>
          </SidePanelSection>
        )}
      {source.source_type === 'sharepoint' &&
        !source.derived &&
        (!connection || hasSpIdentity(connection)) && (
          <SidePanelSection
            title="Folders and sharing"
            description="Choose which sites, libraries and folders are indexed, and who sees each collection."
          >
            <AppLink
              href={`/admin/data-sources?source=${encodeURIComponent(source.id)}&sharepoint=${encodeURIComponent(source.id)}&sp=scope`}
            >
              Add folders
            </AppLink>
            <AppLink
              href={`/admin/data-sources?source=${encodeURIComponent(source.id)}&sharepoint=${encodeURIComponent(source.id)}&sp=share`}
            >
              Edit sharing
            </AppLink>
          </SidePanelSection>
        )}
      {source.source_type === 'sharepoint' && !source.derived && (
        <SharePointOps
          source={source}
          client={client}
          api={api}
          needsIdentity={Boolean(connection) && !hasSpIdentity(connection)}
        />
      )}
      {source.source_type === 'sharepoint' && !source.derived && (
        <SharePointAccess source={source} client={client} connection={actions.connection} />
      )}
      {source.source_type === 'sharepoint' && !source.derived && (
        <SharePointSettings source={source} client={client} connection={actions.connection} />
      )}
      {source.source_type === 'sharepoint' && !source.derived && (
        <SharePointLegacy connectionId={source.id} client={client} />
      )}
      {collectionSync && (
        <CollectionSyncDetail
          source={source}
          client={client}
          connection={connection}
          api={api}
          retryCredentials={actions.connectionState.retry}
        />
      )}
      {!collectionSync && (
        <SidePanelSection title="Pipeline">
          <FactList facts={pipelineFacts(source, actions)} layout="properties" label="Pipeline" />
        </SidePanelSection>
      )}
      {source.tables && !collectionSync && (
        <SidePanelSection title="Tables">
          <FactList facts={tableFacts(source)} layout="properties" label="Tables" />
        </SidePanelSection>
      )}
      {source.feeds && !collectionSync && (
        <SidePanelSection title="Who it reaches">
          <FactList facts={feedFacts(source)} layout="properties" label="Who it reaches" />
        </SidePanelSection>
      )}
      {source.derived ? (
        <DerivedSection source={source} actions={actions} />
      ) : (
        <SidePanelSection title="Connection">
          {connection ? (
            <FactList
              facts={connectionFacts(source, connection, actions)}
              layout="properties"
              label="Connection"
            />
          ) : (
            <StateView
              state={actions.connectionState.isError ? 'failed' : 'loading'}
              message={
                actions.connectionState.isError
                  ? `Failed to load the connection: ${actions.connectionState.error ? humanError(actions.connectionState.error) : ''}`
                  : 'Loading the connection…'
              }
            />
          )}
        </SidePanelSection>
      )}
      {connection && source.source_type === 'keboola' && (
        <ChatTools connection={connection} actions={actions} />
      )}
    </>
  )
}
