import { AppLink } from '../../patterns/AppLink'
import type { ReactNode } from 'react'
import { Badge, Button, Switch } from '@keboola/design'
import { SettingRow } from '../../patterns/SettingRow'
import {
  CopyValue,
  EditableRows,
  FactList,
  IndexBody,
  Note,
  ResourceChip,
  RowActions,
  StateView,
  StatusMark,
  type Column,
  type DetailSection,
  type EditableRowEntry,
  type Fact,
  type OverflowMenuItem,
  type PageHeaderFact,
  type PageHeaderStatus,
  type RowAction,
} from '../../patterns'
import type { FormSection, FormValues } from '../../patterns/FormPage'
import {
  authOptions,
  SCOPE_OPTIONS,
  settingsValues,
  staleAuthMessage,
  TRANSPORT_OPTIONS,
} from './settings'
import { creatorLabel, sourceStatus } from '../mcp-sources/status'
import { DISPLAY_NAME_MAX, mcpDisplayNamesOn } from '../mcp-sources/displayName'
import { listerCandidates } from '../linked-apps/lister'
import { sourceStatusMark } from '../mcp-sources/columns'
import {
  authLabel,
  endpointText,
  isOauth,
  isPerUser,
  settingsSummary,
  lastCheckLines,
  MEMBER_ACCESS_OFF,
  myConnectionState,
  myConnectionText,
  oauthClientSecretText,
  showsPerUserCoverage,
  showsVaultSecret,
  statusNotes,
  toolCountText,
  vaultStatus,
  writesText,
} from './copy'
import {
  initialValues,
  READ_ONLY_MARK_NEEDS_POSTGRES,
  readOnlyMarkAction,
  TOOL_ACCESS_TEXT,
  toolAccess,
  validateExposedName,
  validateSchedule,
} from './tools'
import { instructionsSection, type InstructionsContext } from './instructions'
import type {
  MCPSourceDetail,
  MCPToolProposal,
  MCPToolSummary,
  MySecretStatus,
  PerUserSecretCoverage,
} from './types'
import { pluralize } from '../../patterns/pluralize'

function Muted({ children }: { children: ReactNode }) {
  return <p className="tw:text-sm tw:text-muted-foreground">{children}</p>
}

export function headerStatus(source: MCPSourceDetail): PageHeaderStatus {
  return sourceStatusMark(source)
}

export function headerFacts(source: MCPSourceDetail): PageHeaderFact[] {
  return [
    { label: 'Tools', value: toolCountText(source.tool_count) },
    { label: 'Auth', value: authLabel(source.auth_method) },
    { label: 'Scope', value: isPerUser(source) ? 'Per user' : 'Shared' },
    { label: 'Created', value: source.created_at?.slice(0, 10) || '—' },
  ]
}

export function TestConnectionButton({
  pending,
  onTest,
}: {
  pending: boolean
  onTest: () => void
}) {
  return (
    <Button disabled={pending} onClick={onTest}>
      {pending ? 'Testing…' : 'Test connection'}
    </Button>
  )
}

export function EditInBuilderButton({ sourceId }: { sourceId: string }) {
  return (
    <Button asChild variant="secondary">
      <AppLink href={`/admin/mcp-sources/${encodeURIComponent(sourceId)}/edit`}>
        Edit in builder
      </AppLink>
    </Button>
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
    { label: 'Transport', value: source.transport },
    { label: 'Endpoint', value: <code>{endpointText(source)}</code> },
    { label: 'Auth secret env', value: source.auth_secret_env || '—' },
    { label: 'Enabled', value: source.enabled ? 'yes' : 'no' },
    { label: 'Created by', value: creatorLabel(source) },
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
      collapsible: 'open',
      body: <FactList facts={configurationFacts(source)} />,
    },
    { id: 'last-check', title: 'Last check', body: <LastCheck source={source} /> },
  ]
}

export interface MemberAccessView {
  enabled: boolean
  groups: { id: string; name: string }[]
  allowWrites: boolean
  retry?: () => void
  onAllowWritesChange?: (on: boolean) => void
  savingWrites?: boolean
}

export interface SourceSectionsContext {
  memberAccess: MemberAccessView | null
  form: (section: FormSection) => ReactNode
  onSetSecret: (values: FormValues) => Promise<unknown>
  oauth: {
    registering: boolean
    onRegister: () => void
    manual: {
      open: boolean
      generation: number
      values: FormValues
      agentRedirectUri: string | null
    }
    onOpenManual: () => void
    onSaveManual: (values: FormValues) => Promise<unknown>
  }
  my: {
    status: MySecretStatus | undefined
    failed: boolean
    onSave: (values: FormValues) => Promise<unknown>
    onTest: () => Promise<{ ok: boolean; message: string }>
  }
  discover: {
    proposals: MCPToolProposal[] | null
    introspecting: boolean
    onIntrospect: () => void
    onSave: (entries: EditableRowEntry<MCPToolProposal>[]) => Promise<unknown>
    onDirtyChange: (dirty: boolean) => void
  }
  onSaveSettings: (values: FormValues) => Promise<unknown>
  instructions: InstructionsContext
  tools: {
    onMaterialize: (tool: MCPToolSummary) => void
    onDelete: (tool: MCPToolSummary) => void
    busyToolId: string | null
    onReadOnlyMark: (tool: MCPToolSummary, marked: boolean) => void
    markingToolId: string | null
  }
}

function memberAccessSection(source: MCPSourceDetail, view: MemberAccessView): DetailSection {
  return {
    id: 'member-access',
    title: 'Member Access',
    actions: (
      <RowActions
        actions={[
          { label: 'Edit', href: `/admin/mcp-sources/${encodeURIComponent(source.id)}/edit` },
        ]}
      />
    ),
    body: view.retry ? (
      <StateView
        state="failed"
        message="Couldn't load who this source is enabled for."
        action={
          <Button variant="secondary" onClick={view.retry}>
            Try again
          </Button>
        }
      />
    ) : view.enabled ? (
      <>
        <div className="tw:flex tw:flex-wrap tw:gap-2">
          {view.groups.map((group) => (
            <ResourceChip key={group.id} kind="group" name={group.name} size="sm" />
          ))}
        </div>
        {view.onAllowWritesChange ? (
          <SettingRow
            label="Allow write tools"
            description={writesText(view.allowWrites)}
            disabled={view.savingWrites}
            control={({ controlId, descriptionId }) => (
              <Switch
                id={controlId}
                aria-describedby={descriptionId}
                checked={view.allowWrites}
                disabled={view.savingWrites}
                onCheckedChange={(next) => view.onAllowWritesChange?.(next === true)}
              />
            )}
          />
        ) : (
          <Muted>{writesText(view.allowWrites)}</Muted>
        )}
      </>
    ) : (
      <Muted>{MEMBER_ACCESS_OFF}</Muted>
    ),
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
    meta: pluralize(count, 'user'),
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

function agentClientIntro(redirectUri: string): ReactNode {
  return (
    <>
      <Muted>
        Google’s MCP servers accept only a client marked “Use this client for an AI-powered agent”.
        In Google Cloud, create a Web application client with that option on, separate from the
        client people sign in to this instance with, give it the redirect URL below and enable the
        service’s MCP API in the same project.
      </Muted>
      <CopyValue label="Redirect URL to give the app" value={redirectUri} />
    </>
  )
}

function manualOAuthSection(ctx: SourceSectionsContext): FormSection {
  const { agentRedirectUri } = ctx.oauth.manual
  return {
    id: `oauth-manual-${ctx.oauth.manual.generation}`,
    title: 'Manual OAuth client',
    ...(agentRedirectUri !== null ? { intro: agentClientIntro(agentRedirectUri) } : {}),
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
        {client?.google_sign_in_client && (
          <Note
            tone="warn"
            heading="Google refuses this sign-in client"
            actions={
              ctx.oauth.manual.open
                ? undefined
                : [{ label: 'Enter manually instead', onClick: ctx.oauth.onOpenManual }]
            }
          >
            This source uses the instance’s Google sign-in app, and Google’s MCP servers accept only
            a client marked “Use this client for an AI-powered agent”. Enter a separate client with
            that option on; people then connect again.
          </Note>
        )}
        {client && (
          <FactList
            facts={[
              { label: 'Issuer', value: <code>{client.issuer || '—'}</code> },
              { label: 'Client ID', value: <code>{client.client_id}</code> },
              { label: 'Client secret', value: oauthClientSecretText(client.has_client_secret) },
              { label: 'Redirect URL', value: <code>{client.redirect_uri || '—'}</code> },
            ]}
          />
        )}
        {ctx.oauth.manual.open && ctx.form(manualOAuthSection(ctx))}
      </>
    ),
  }
}

const MY_SECRET_DESCRIPTION =
  'This source is per_user-scoped: every analyst connects their own credential (yours is what Introspect / Test connection run under). Analysts do this in Settings › Connections (/settings/connections); as an admin you can connect yours right here. Write-only — the value is never shown back.'

const MY_OAUTH_DESCRIPTION =
  'This source is OAuth-authenticated: every analyst authorizes their own account in their browser (yours is what Introspect / Test connection run under). Analysts do this on Settings › Connections; as an admin you can connect yours right here.'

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
            <StatusMark tone="unavailable" label="Disabled" quiet />
          </span>
        )}
      </>
    ),
  },
  {
    id: 'access',
    header: 'Access',
    cell: (t) => <AccessBadge tool={t} />,
  },
  {
    id: 'schedule',
    header: 'Schedule',
    cell: (t) => (t.schedule ? <code>{t.schedule}</code> : '—'),
  },
]

function AccessBadge({ tool }: { tool: MCPToolSummary }) {
  const access = toolAccess(tool)
  if (!access) return '—'
  const text = TOOL_ACCESS_TEXT[access]
  if (!text.color) return <span title={text.title}>{text.label}</span>
  return (
    <Badge color={text.color} title={text.title}>
      {text.label}
    </Badge>
  )
}

function readOnlyMarkItem(
  tool: MCPToolSummary,
  marksStored: boolean,
  ctx: SourceSectionsContext,
): OverflowMenuItem | null {
  const action = readOnlyMarkAction(tool, marksStored)
  if (!action) return null
  const busy = ctx.tools.markingToolId === tool.tool_id
  const marked = action === 'mark'
  return {
    label: busy ? 'Saving…' : marked ? 'Mark read-only' : 'Remove read-only mark',
    description: marked
      ? 'Workflows may read with it, and it can run in chat without an approval card.'
      : 'Chat asks for approval again unless another grant allows the call, and workflows can no longer read with it.',
    disabled: ctx.tools.markingToolId !== null,
    disabledReason: busy ? 'Saving the read-only mark.' : 'Another tool is being saved.',
    onSelect: () => ctx.tools.onReadOnlyMark(tool, marked),
  }
}

function toolMenu(
  tool: MCPToolSummary,
  marksStored: boolean,
  ctx: SourceSectionsContext,
): OverflowMenuItem[] {
  const items: OverflowMenuItem[] = []
  if (tool.mode === 'passthrough') {
    items.push({
      label: 'Grants',
      description: 'Manage which groups can call this passthrough tool.',
      href: `/admin/mcp-tools/${encodeURIComponent(tool.tool_id)}/grants`,
    })
  }
  const mark = readOnlyMarkItem(tool, marksStored, ctx)
  if (mark) items.push(mark)
  if (tool.mode === 'materialize') {
    const busy = ctx.tools.busyToolId === tool.tool_id
    items.push({
      label: busy ? 'Materializing…' : 'Materialize now',
      disabled: !tool.enabled || busy,
      disabledReason: tool.enabled ? 'Materializing this tool now.' : 'Enable the tool first.',
      onSelect: () => ctx.tools.onMaterialize(tool),
    })
  }
  items.push({
    label: 'Delete',
    danger: true,
    separator: true,
    onSelect: () => ctx.tools.onDelete(tool),
  })
  return items
}

function registeredToolsSection(
  source: MCPSourceDetail,
  ctx: SourceSectionsContext,
): DetailSection {
  const rows = source.tools
  const marksStored = source.read_only_marks_stored
  const hasPassthrough = rows.some((t) => t.mode === 'passthrough')
  return {
    id: 'registered-tools',
    title: 'Registered tools for this source',
    meta: toolCountText(rows.length),
    body: (
      <>
        {!marksStored && hasPassthrough && <Muted>{READ_ONLY_MARK_NEEDS_POSTGRES}</Muted>}
        <IndexBody
          columns={TOOL_COLUMNS}
          rows={rows}
          rowKey={(t) => t.tool_id}
          state={rows.length ? 'ready' : 'empty'}
          messages={{ loading: null, empty: 'No tools registered for this source yet.' }}
          rowActions={{
            label: (t) => `Actions for ${t.exposed_name ?? t.tool_id}`,
            menu: (t) => toolMenu(t, marksStored, ctx),
          }}
        />
      </>
    ),
  }
}

function linkedAppsSection(source: MCPSourceDetail): DetailSection {
  return {
    id: 'linked-apps',
    title: 'Apps this server lists',
    actions: (
      <RowActions
        actions={[
          {
            label: 'Publish its apps',
            href: `/admin/linked-apps?source=${encodeURIComponent(source.id)}`,
          },
        ]}
      />
    ),
    body: (
      <Muted>
        This server lists apps. Read its list and choose the apps and the groups that get them on
        Publish apps.
      </Muted>
    ),
  }
}

function nameFields(source: MCPSourceDetail): FormSection['fields'] {
  if (!mcpDisplayNamesOn()) return [{ kind: 'text', name: 'name', label: 'Display name' }]
  return [
    {
      kind: 'text',
      name: 'display_name',
      label: 'Display name',
      placeholder: (source.name ?? '').replace(/_/g, ' '),
      maxLength: DISPLAY_NAME_MAX,
      help: 'What people see in lists, connections and chat.',
    },
    {
      kind: 'readonly',
      name: 'identifier',
      label: 'Technical name',
      value: source.name ?? source.id,
      help: 'Names the source’s tables and tools. It does not change when you rename the source.',
    },
  ]
}

function settingsSection(source: MCPSourceDetail, ctx: SourceSectionsContext): DetailSection {
  const stdio = (values: FormValues) => values.transport === 'stdio'
  const section: FormSection = {
    id: 'advanced-settings',
    title: 'Advanced settings',
    fields: [
      ...nameFields(source),
      { kind: 'select', name: 'transport', label: 'Transport', options: TRANSPORT_OPTIONS },
      { kind: 'text', name: 'command', label: 'Command', visibleWhen: stdio },
      {
        kind: 'multiline',
        name: 'args',
        label: 'Arguments',
        help: 'One per line.',
        visibleWhen: stdio,
      },
      {
        kind: 'text',
        name: 'url',
        label: 'Endpoint URL',
        placeholder: 'https://…',
        visibleWhen: (values) => !stdio(values),
      },
      { kind: 'select', name: 'scope', label: 'Secret scope', options: SCOPE_OPTIONS },
      {
        kind: 'multiline',
        name: 'connect_hint',
        label: 'Connect hint',
        placeholder: 'Generate a token in Settings → API, then paste it below.',
        help: 'Shown to analysts on the connect page for a per_user source — where to obtain their personal token. Markdown supported.',
      },
      {
        kind: 'multiline',
        name: 'env',
        label: 'Environment variables',
        placeholder: 'CRM_API_URL=https://api.example.com\nREGION=eu',
        help: 'Non-secret env vars passed to the stdio subprocess (KEY=VALUE per line).',
      },
      {
        kind: 'select',
        name: 'auth_method',
        label: 'Auth method',
        options: authOptions(source.auth_method),
        help: (values) => staleAuthMessage(values),
      },
      {
        kind: 'text',
        name: 'auth_secret_env',
        label: 'Auth secret env var (legacy)',
        help: 'Names a host env var holding the secret. Prefer the vault secret, which needs no host env var.',
      },
      { kind: 'toggle', name: 'enabled', label: 'Enabled' },
    ],
    values: settingsValues(source),
    submitLabel: 'Save config',
    onSubmit: ctx.onSaveSettings,
  }
  return {
    id: 'advanced-settings',
    title: 'Advanced settings',
    meta: settingsSummary(source),
    collapsible: 'closed',
    body: ctx.form(section),
  }
}

export function mainSections(source: MCPSourceDetail, ctx: SourceSectionsContext): DetailSection[] {
  const sections: DetailSection[] = []
  if (showsVaultSecret(source)) sections.push(vaultSection(source, ctx))
  if (showsPerUserCoverage(source)) sections.push(coverageSection(source))
  if (isOauth(source)) sections.push(oauthSection(source, ctx))
  if (isPerUser(source)) sections.push(myConnectionSection(source, ctx))
  if (ctx.memberAccess) sections.push(memberAccessSection(source, ctx.memberAccess))
  sections.push(discoverSection(source, ctx), registeredToolsSection(source, ctx))
  if (listerCandidates(source.tools).length > 0) sections.push(linkedAppsSection(source))
  if (source.instructions) {
    sections.push(instructionsSection(source, source.instructions, ctx.instructions))
  }
  sections.push(settingsSection(source, ctx))
  return sections
}
