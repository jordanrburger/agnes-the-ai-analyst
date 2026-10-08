import type { ReactNode } from 'react'
import { Badge, StatusDot } from '@keboola/design'
import {
  EditableRows,
  FactList,
  IndexBody,
  Note,
  RowActions,
  type Column,
  type DetailSection,
  type EditableRowEntry,
  type Fact,
  type RowAction,
} from '../../patterns'
import type { FormSection, FormValues } from '../../patterns/FormPage'
import { creatorLabel, sourceStatus } from '../mcp-sources/status'
import {
  authLabel,
  endpointText,
  isOauth,
  isPerUser,
  lastCheckLines,
  myConnectionState,
  myConnectionText,
  oauthClientSecretText,
  showsPerUserCoverage,
  showsVaultSecret,
  statusNotes,
  toolCountText,
  vaultStatus,
} from './copy'
import { initialValues, validateExposedName, validateSchedule } from './tools'
import type {
  MCPSourceDetail,
  MCPToolProposal,
  MCPToolSummary,
  MySecretStatus,
  PerUserSecretCoverage,
} from './types'

function Muted({ children }: { children: ReactNode }) {
  return <p className="tw:text-sm tw:text-muted-foreground">{children}</p>
}

export function HeaderBadges({ source }: { source: MCPSourceDetail }) {
  const status = sourceStatus(source)
  return (
    <>
      <Badge color="gray-inverse">
        <StatusDot status={status.dot} />
        {status.label}
      </Badge>
      <Badge color="gray-inverse">{toolCountText(source.tool_count)}</Badge>
      <Badge color="gray-inverse">{authLabel(source.auth_method)}</Badge>
      {source.possible_duplicate && <Badge color="orange">Possible duplicate</Badge>}
    </>
  )
}

export function StatusNotes({ source }: { source: MCPSourceDetail }) {
  const urlRefused = sourceStatus(source).kind === 'url-refused'
  return (
    <>
      {statusNotes(source, urlRefused).map((line) => (
        <Note key={line} tone="warn">
          {line}
        </Note>
      ))}
    </>
  )
}

function configurationFacts(source: MCPSourceDetail): Fact[] {
  return [
    { label: 'ID', value: <code>{source.id}</code> },
    { label: 'Name', value: source.name },
    { label: 'Transport', value: source.transport },
    { label: 'Endpoint', value: <code>{endpointText(source)}</code> },
    { label: 'Auth method', value: source.auth_method || '—' },
    { label: 'Auth secret env', value: source.auth_secret_env || '—' },
    { label: 'Enabled', value: source.enabled ? 'yes' : 'no' },
    { label: 'Created by', value: creatorLabel(source) },
    { label: 'Created at', value: source.created_at || '—' },
  ]
}

function LastCheck({ source }: { source: MCPSourceDetail }) {
  const { status, lines } = lastCheckLines(source.last_check)
  return (
    <>
      <p className="tw:text-sm">{status}</p>
      {lines.map((line) => (
        <Muted key={line}>{line}</Muted>
      ))}
    </>
  )
}

export function asideSections(source: MCPSourceDetail): DetailSection[] {
  return [
    {
      id: 'configuration',
      title: 'Configuration',
      actions: (
        <RowActions
          actions={[
            {
              label: 'Edit in builder',
              href: `/admin/mcp-sources/${encodeURIComponent(source.id)}/edit`,
            },
          ]}
        />
      ),
      body: <FactList facts={configurationFacts(source)} />,
    },
    { id: 'last-check', title: 'Last check', body: <LastCheck source={source} /> },
  ]
}

export interface SourceSectionsContext {
  form: (section: FormSection) => ReactNode
  onSetSecret: (values: FormValues) => Promise<unknown>
  onClearSecret: () => void
  oauth: {
    registering: boolean
    onRegister: () => void
    manual: { open: boolean; generation: number; values: FormValues }
    onOpenManual: () => void
    onSaveManual: (values: FormValues) => Promise<unknown>
  }
  my: {
    status: MySecretStatus | undefined
    failed: boolean
    onSave: (values: FormValues) => Promise<unknown>
    onTest: () => Promise<{ ok: boolean; message: string }>
    onDisconnect: () => void
  }
  discover: {
    proposals: MCPToolProposal[] | null
    generation: number
    introspecting: boolean
    onIntrospect: () => void
    onSave: (entries: EditableRowEntry<MCPToolProposal>[]) => Promise<unknown>
    onDirtyChange: (dirty: boolean) => void
  }
  tools: {
    onMaterialize: (tool: MCPToolSummary) => void
    onDelete: (tool: MCPToolSummary) => void
    busyToolId: string | null
  }
}

const VAULT_DESCRIPTION =
  'Store this source’s secret encrypted at rest in the vault — no host env var needed. The value is write-only: it can be set, rotated, or cleared, but never read back.'

const VAULT_PER_USER_NOTE =
  'This source is per_user-scoped, so an analyst’s own call never borrows this secret — only their own connection (below) does. This one only backs runs with no signed-in caller, like scheduled tool discovery.'

function vaultSection(source: MCPSourceDetail, ctx: SourceSectionsContext): DetailSection {
  const status = vaultStatus(source)
  const section: FormSection = {
    id: 'vault-secret',
    title: 'Vault secret',
    description: VAULT_DESCRIPTION,
    intro: isPerUser(source) ? <Muted>{VAULT_PER_USER_NOTE}</Muted> : undefined,
    fields: [
      {
        kind: 'secret',
        name: 'value',
        label: 'Secret',
        state: source.has_vault_secret ? 'set' : 'unset',
        placeholder: 'Enter secret value to set or rotate',
      },
    ],
    values: { value: '' },
    submitLabel: 'Set / rotate',
    onSubmit: ctx.onSetSecret,
  }
  return {
    id: 'vault-secret',
    title: 'Vault secret',
    meta: status.text,
    actions: source.has_vault_secret ? (
      <RowActions actions={[{ label: 'Clear', tone: 'danger', onClick: ctx.onClearSecret }]} />
    ) : undefined,
    body: ctx.form(section),
  }
}

function coverageUser(row: PerUserSecretCoverage): string {
  const label = row.name || row.email || row.user_id
  return row.name && row.email ? `${label} (${row.email})` : label
}

const COVERAGE_COLUMNS: Column<PerUserSecretCoverage>[] = [
  { id: 'user', header: 'User', cell: coverageUser },
  { id: 'connected', header: 'Connected', cell: (row) => row.updated_at?.slice(0, 10) || '—' },
]

function coverageSection(source: MCPSourceDetail): DetailSection {
  const rows = source.per_user_secrets
  const count = rows.length
  return {
    id: 'per-user-coverage',
    title: 'Per-user secret coverage',
    meta: `${count} user${count === 1 ? '' : 's'}`,
    body: (
      <IndexBody
        columns={COVERAGE_COLUMNS}
        rows={rows}
        rowKey={(row) => row.user_id}
        state={count ? 'ready' : 'empty'}
        messages={{
          loading: null,
          empty: 'No analyst has connected their own secret for this source yet.',
        }}
      />
    ),
  }
}

const OAUTH_DESCRIPTION =
  'Register an OAuth client for this source’s authorization server before any analyst can connect their own account. Auto-discovery (RFC 9728 + RFC 8414 + dynamic client registration) works for most servers; use manual entry for one that doesn’t support DCR.'

function manualOAuthSection(ctx: SourceSectionsContext): FormSection {
  return {
    id: `oauth-manual-${ctx.oauth.manual.generation}`,
    title: 'Manual OAuth client',
    fields: [
      {
        kind: 'text',
        name: 'client_id',
        label: 'Client ID',
        required: true,
        placeholder: 'Client ID',
      },
      {
        kind: 'secret',
        name: 'client_secret',
        label: 'Client secret',
        state: 'unset',
        placeholder: 'Client secret (leave blank for a public/PKCE-only client)',
      },
      {
        kind: 'text',
        name: 'authorization_endpoint',
        label: 'Authorization endpoint',
        required: true,
        placeholder: 'Authorization endpoint (https://…)',
      },
      {
        kind: 'text',
        name: 'token_endpoint',
        label: 'Token endpoint',
        required: true,
        placeholder: 'Token endpoint (https://…)',
      },
      {
        kind: 'text',
        name: 'issuer',
        label: 'Issuer',
        placeholder: 'Issuer (optional — defaults to the authorization endpoint’s origin)',
      },
      {
        kind: 'text',
        name: 'scopes',
        label: 'Scopes',
        placeholder: 'Scopes (optional, space-separated)',
      },
    ],
    values: ctx.oauth.manual.values,
    submitLabel: 'Save manual client',
    onSubmit: ctx.oauth.onSaveManual,
  }
}

function oauthSection(source: MCPSourceDetail, ctx: SourceSectionsContext): DetailSection {
  const client = source.oauth_client
  const actions: RowAction[] = [
    {
      label: ctx.oauth.registering
        ? 'Registering…'
        : client
          ? 'Re-register'
          : 'Register OAuth client',
      tone: 'primary',
      disabled: ctx.oauth.registering,
      onClick: ctx.oauth.onRegister,
    },
  ]
  if (!ctx.oauth.manual.open) {
    actions.push({ label: 'Enter manually instead', onClick: ctx.oauth.onOpenManual })
  }
  return {
    id: 'oauth-client',
    title: 'OAuth client',
    meta: client ? 'Registered' : 'Not registered — analysts cannot connect yet',
    actions: <RowActions actions={actions} />,
    body: (
      <>
        <Muted>{OAUTH_DESCRIPTION}</Muted>
        {client && (
          <FactList
            facts={[
              { label: 'Issuer', value: <code>{client.issuer || '—'}</code> },
              { label: 'Client ID', value: <code>{client.client_id}</code> },
              { label: 'Client secret', value: oauthClientSecretText(client.has_client_secret) },
            ]}
          />
        )}
        {ctx.oauth.manual.open && ctx.form(manualOAuthSection(ctx))}
      </>
    ),
  }
}

const MY_SECRET_DESCRIPTION =
  'This source is per_user-scoped: every analyst connects their own credential (yours is what Introspect / Test connection run under). Analysts do this on My connections (/me/connections); as an admin you can connect yours right here. Write-only — the value is never shown back.'

const MY_OAUTH_DESCRIPTION =
  'This source is OAuth-authenticated: every analyst authorizes their own account in their browser (yours is what Introspect / Test connection run under). Analysts do this on My connections; as an admin you can connect yours right here.'

function myStatusText(ctx: SourceSectionsContext): string {
  if (ctx.my.failed) return 'Status unavailable'
  return ctx.my.status ? myConnectionText(ctx.my.status) : 'Loading…'
}

function myOAuthBody(source: MCPSourceDetail): ReactNode {
  if (!source.oauth_client) {
    return (
      <Muted>
        No OAuth client is registered for this source yet — register one above before connecting.
      </Muted>
    )
  }
  return <Muted>{MY_OAUTH_DESCRIPTION}</Muted>
}

function myOAuthActions(source: MCPSourceDetail, ctx: SourceSectionsContext): RowAction[] {
  if (!source.oauth_client) return []
  const state = ctx.my.status ? myConnectionState(ctx.my.status) : 'none'
  const actions: RowAction[] = [
    {
      label: state === 'none' ? 'Connect your account' : 'Reconnect',
      tone: 'primary',
      href: `/api/mcp/sources/${encodeURIComponent(source.id)}/oauth/authorize?origin=admin`,
    },
  ]
  if (state !== 'none') {
    actions.push({ label: 'Disconnect', tone: 'danger', onClick: ctx.my.onDisconnect })
  }
  return actions
}

function myConnectionSection(source: MCPSourceDetail, ctx: SourceSectionsContext): DetailSection {
  if (isOauth(source)) {
    return {
      id: 'my-connection',
      title: 'Your connection',
      meta: source.oauth_client
        ? myStatusText(ctx)
        : 'Register an OAuth client above before connecting',
      actions: <RowActions actions={myOAuthActions(source, ctx)} />,
      body: myOAuthBody(source),
    }
  }
  const state = ctx.my.status ? myConnectionState(ctx.my.status) : 'none'
  const section: FormSection = {
    id: 'my-connection',
    title: 'Your connection',
    description: MY_SECRET_DESCRIPTION,
    fields: [
      {
        kind: 'secret',
        name: 'value',
        label: 'Personal token',
        state: state === 'connected' ? 'set' : 'unset',
        placeholder: 'Paste your personal token for this source',
      },
    ],
    values: { value: '' },
    submitLabel: 'Save',
    test: { label: 'Test', run: ctx.my.onTest },
    onSubmit: ctx.my.onSave,
  }
  return {
    id: 'my-connection',
    title: 'Your connection',
    meta: myStatusText(ctx),
    actions:
      state === 'none' ? undefined : (
        <RowActions
          actions={[{ label: 'Disconnect', tone: 'danger', onClick: ctx.my.onDisconnect }]}
        />
      ),
    body: ctx.form(section),
  }
}

const DISCOVER_DESCRIPTION =
  'Connect to the upstream MCP server, list its tools, and run the heuristic classifier. Pick a mode per tool, optionally override the exposed name, and click Save selected tools.'

const MODE_OPTIONS = [
  { value: 'materialize', label: 'materialize' },
  { value: 'passthrough', label: 'passthrough' },
  { value: 'skip', label: 'skip' },
]

function ProposalCell({
  proposal,
  registered,
}: {
  proposal: MCPToolProposal
  registered: readonly MCPToolSummary[]
}) {
  const isRegistered = registered.some((tool) => tool.original_name === proposal.name)
  return (
    <>
      <code>{proposal.name}</code>
      {proposal.description && <Muted>{proposal.description}</Muted>}
      {proposal.reason && <Muted>Classifier: {proposal.reason}</Muted>}
      {isRegistered && <Muted>Already registered — choose a mode to re-overwrite.</Muted>}
    </>
  )
}

const NO_PROPOSALS: MCPToolProposal[] = []

function discoverSection(source: MCPSourceDetail, ctx: SourceSectionsContext): DetailSection {
  const proposals = ctx.discover.proposals ?? NO_PROPOSALS
  const registered = source.tools
  return {
    id: 'discover-tools',
    title: 'Discover tools',
    actions: (
      <RowActions
        actions={[
          {
            label: ctx.discover.introspecting ? 'Connecting and classifying…' : 'Introspect now',
            tone: 'primary',
            disabled: ctx.discover.introspecting,
            onClick: ctx.discover.onIntrospect,
          },
        ]}
      />
    ),
    body: (
      <>
        <Muted>{DISCOVER_DESCRIPTION}</Muted>
        <EditableRows
          key={ctx.discover.generation}
          label="Discovered tools"
          rows={proposals}
          rowKey={(p) => p.name}
          rowLabel={(p) => p.name}
          describe={{
            header: 'Tool',
            cell: (p) => <ProposalCell proposal={p} registered={registered} />,
          }}
          columns={[
            { id: 'mode', header: 'Mode', kind: 'choice', options: MODE_OPTIONS },
            {
              id: 'exposed_name',
              header: 'Exposed name',
              kind: 'text',
              placeholder: 'exposed_name',
              enabledWhen: (values) => values.mode !== 'skip',
              validate: (_value, values, all) =>
                validateExposedName(proposals, registered, values, all),
            },
            {
              id: 'schedule',
              header: 'Schedule',
              kind: 'text',
              placeholder: '0 */6 * * *',
              enabledWhen: (values) => values.mode === 'materialize',
              validate: validateSchedule,
            },
          ]}
          initial={(p) => initialValues(p, registered, source.name)}
          submitLabel="Save selected tools"
          busyLabel="Saving…"
          empty="No tools discovered yet — click Introspect now to fetch them from the upstream server."
          onSubmit={ctx.discover.onSave}
          onDirtyChange={ctx.discover.onDirtyChange}
        />
      </>
    ),
  }
}

const DISABLED_TITLE =
  'Disabled: not callable and not materialized. Switch it back on from the source’s edit page.'

const TOOL_COLUMNS: Column<MCPToolSummary>[] = [
  { id: 'original', header: 'Original', cell: (t) => <code>{t.original_name}</code> },
  { id: 'exposed', header: 'Exposed name', cell: (t) => <code>{t.exposed_name}</code> },
  {
    id: 'mode',
    header: 'Mode',
    cell: (t) => (
      <>
        {t.mode}
        {!t.enabled && (
          <span title={DISABLED_TITLE}>
            {' '}
            <Badge color="gray-inverse">disabled</Badge>
          </span>
        )}
      </>
    ),
  },
  {
    id: 'schedule',
    header: 'Schedule',
    cell: (t) => (t.schedule ? <code>{t.schedule}</code> : '—'),
  },
]

function toolActions(tool: MCPToolSummary, ctx: SourceSectionsContext): RowAction[] {
  const actions: RowAction[] = []
  if (tool.mode === 'passthrough') {
    actions.push({
      label: 'Grants',
      href: `/admin/mcp-tools/${encodeURIComponent(tool.tool_id)}/grants`,
      title: 'Manage which groups can call this passthrough tool',
    })
  }
  if (tool.mode === 'materialize') {
    actions.push({
      label: ctx.tools.busyToolId === tool.tool_id ? 'Materializing…' : 'Materialize now',
      disabled: !tool.enabled || ctx.tools.busyToolId === tool.tool_id,
      onClick: () => ctx.tools.onMaterialize(tool),
    })
  }
  actions.push({ label: 'Delete', tone: 'danger', onClick: () => ctx.tools.onDelete(tool) })
  return actions
}

function registeredToolsSection(
  source: MCPSourceDetail,
  ctx: SourceSectionsContext,
): DetailSection {
  const rows = source.tools
  return {
    id: 'registered-tools',
    title: 'Registered tools for this source',
    meta: toolCountText(rows.length),
    body: (
      <IndexBody
        columns={TOOL_COLUMNS}
        rows={rows}
        rowKey={(t) => t.tool_id}
        state={rows.length ? 'ready' : 'empty'}
        messages={{ loading: null, empty: 'No tools registered for this source yet.' }}
        rowActions={(t) => <RowActions actions={toolActions(t, ctx)} />}
      />
    ),
  }
}

export function mainSections(source: MCPSourceDetail, ctx: SourceSectionsContext): DetailSection[] {
  const sections: DetailSection[] = []
  if (showsVaultSecret(source)) sections.push(vaultSection(source, ctx))
  if (showsPerUserCoverage(source)) sections.push(coverageSection(source))
  if (isOauth(source)) sections.push(oauthSection(source, ctx))
  if (isPerUser(source)) sections.push(myConnectionSection(source, ctx))
  sections.push(discoverSection(source, ctx), registeredToolsSection(source, ctx))
  return sections
}
