import { Checkbox, FormGroup, Label, Select, TextInput, Textarea } from '@keboola/design'
import type { ReactNode } from 'react'
import {
  AppLink,
  EditableRows,
  FactList,
  Note,
  SidePanelSection,
  StateView,
  type EditableColumn,
} from '../../patterns'
import { TreePicker, type TreeNode, type TreePick } from '../../patterns/TreePicker'
import { useKeyedRows } from './keyedRows'
import {
  SF_AUTH_TYPES,
  SF_MODES,
  type Confirmations,
  type SemanticNote,
  type SfAuth,
  type SfForm,
  type SfRefusal,
  type SfRow,
} from './snowflake'
import type { SourceConnection, SourceTablesListing } from './types'
import { humanError } from '../../api/errorMessages'

const PASSPHRASE_WORDS: Record<string, string> = {
  set: 'Set',
  unencrypted: 'None (unencrypted key)',
  absent: 'Not set',
}

function StoredCredential({ row }: { row: SourceConnection }) {
  const auth: SfAuth =
    typeof row.config === 'object' && row.config?.auth_type === 'key_pair' ? 'key_pair' : 'password'
  if (!row.has_secret)
    return (
      <Note tone="warn" heading="No Snowflake credential stored yet">
        {`Save a ${auth === 'key_pair' ? 'private key' : 'password'} here first. Registering works, but nothing can query these tables until it is stored.`}
      </Note>
    )
  const facts = [
    { label: 'Credential', value: auth === 'key_pair' ? 'Key-pair · vault' : 'Password · vault' },
  ]
  if (auth === 'key_pair' && row.passphrase_state)
    facts.push({
      label: 'Key passphrase',
      value: PASSPHRASE_WORDS[row.passphrase_state] ?? row.passphrase_state,
    })
  return <FactList label="Stored credential" facts={facts} />
}

export interface SnowflakeConnectBodyProps {
  form: SfForm
  onForm: (form: SfForm) => void
  connection: { data: SourceConnection | undefined; isPending: boolean; isError: boolean }
  refusal: SfRefusal | null
  confirm: Confirmations
  onConfirm: (confirm: Confirmations) => void
}

export function SnowflakeConnectBody({
  form,
  onForm,
  connection,
  refusal,
  confirm,
  onConfirm,
}: SnowflakeConnectBodyProps) {
  if (connection.isPending)
    return <StateView state="loading" message="Loading the Snowflake connection…" />
  const row = connection.data
  const set =
    (
      key:
        | 'account'
        | 'user'
        | 'password'
        | 'privateKey'
        | 'passphrase'
        | 'database'
        | 'warehouse'
        | 'role',
    ) =>
    (value: string) =>
      onForm({ ...form, [key]: value })
  const clearsPassphrase =
    row?.passphrase_state === 'set' &&
    form.authType === 'key_pair' &&
    form.privateKey.trim() !== '' &&
    form.passphrase.trim() === ''
  return (
    <>
      {connection.isError && (
        <Note tone="warn">
          Could not load the saved Snowflake connection. Saving creates a new default connection.
        </Note>
      )}
      {row && <StoredCredential row={row} />}
      <FormGroup>
        <Label htmlFor="ds-sf-account">Account</Label>
        <TextInput
          id="ds-sf-account"
          value={form.account}
          onValueChange={set('account')}
          placeholder="xy12345 or xy12345.eu-central-1"
          autoComplete="off"
          spellCheck={false}
          required
        />
        <FormGroup.Help>
          Snowflake account identifier, without the <code>.snowflakecomputing.com</code> suffix.
        </FormGroup.Help>
      </FormGroup>
      <FormGroup>
        <Label htmlFor="ds-sf-user">User</Label>
        <TextInput
          id="ds-sf-user"
          value={form.user}
          onValueChange={set('user')}
          placeholder="service user name"
          autoComplete="off"
          spellCheck={false}
          required
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor="ds-sf-auth">Authentication</Label>
        <Select
          id="ds-sf-auth"
          items={SF_AUTH_TYPES.map((a) => ({ value: a.value, label: a.label }))}
          value={form.authType}
          onValueChange={(value) => value && onForm({ ...form, authType: value as SfAuth })}
        />
        <FormGroup.Help>Choose how the wizard stores the Snowflake credential.</FormGroup.Help>
      </FormGroup>
      {form.authType === 'password' ? (
        <>
          <FormGroup>
            <Label htmlFor="ds-sf-password">Password</Label>
            <TextInput
              id="ds-sf-password"
              type="password"
              value={form.password}
              onValueChange={set('password')}
              placeholder={row?.has_secret ? 'Leave empty to keep the stored password' : ''}
              autoComplete="off"
            />
            <FormGroup.Help>
              Stored write-only in the server vault as <code>SNOWFLAKE_PASSWORD</code>.
            </FormGroup.Help>
          </FormGroup>
          <Note tone="warn">
            Snowflake is phasing out single-factor password sign-in for service users. Prefer
            Key-pair.
          </Note>
        </>
      ) : (
        <>
          <FormGroup>
            <Label htmlFor="ds-sf-key">Private key (PEM)</Label>
            <Textarea
              id="ds-sf-key"
              value={form.privateKey}
              onValueChange={set('privateKey')}
              minRows={5}
              maxRows={10}
              placeholder="-----BEGIN PRIVATE KEY-----"
              spellCheck={false}
            />
            <FormGroup.Help>
              Stored write-only in the server vault as <code>SNOWFLAKE_PRIVATE_KEY</code>.
              {row?.has_secret ? ' Leave empty to keep the stored key.' : ''}
            </FormGroup.Help>
          </FormGroup>
          <FormGroup>
            <Label htmlFor="ds-sf-passphrase">Key passphrase (optional)</Label>
            <TextInput
              id="ds-sf-passphrase"
              type="password"
              value={form.passphrase}
              onValueChange={set('passphrase')}
              autoComplete="off"
            />
            <FormGroup.Help>
              Kept in this connection's own slot. Saving a new key with this box empty records the
              key as unencrypted.
            </FormGroup.Help>
          </FormGroup>
          {clearsPassphrase && (
            <Note tone="warn">
              Saving the new key with this box empty clears the stored passphrase. Type the key's
              passphrase if it has one.
            </Note>
          )}
        </>
      )}
      <FormGroup>
        <Label htmlFor="ds-sf-database">Database</Label>
        <TextInput
          id="ds-sf-database"
          value={form.database}
          onValueChange={set('database')}
          autoComplete="off"
          spellCheck={false}
          required
        />
        <FormGroup.Help>The default database for registered tables.</FormGroup.Help>
      </FormGroup>
      <FormGroup>
        <Label htmlFor="ds-sf-warehouse">Warehouse</Label>
        <TextInput
          id="ds-sf-warehouse"
          value={form.warehouse}
          onValueChange={set('warehouse')}
          autoComplete="off"
          spellCheck={false}
          required
        />
        <FormGroup.Help>The compute warehouse queries run on.</FormGroup.Help>
      </FormGroup>
      <FormGroup>
        <Label htmlFor="ds-sf-role">Role (optional)</Label>
        <TextInput
          id="ds-sf-role"
          value={form.role}
          onValueChange={set('role')}
          placeholder="e.g. ACCOUNTADMIN"
          autoComplete="off"
          spellCheck={false}
        />
      </FormGroup>
      <FormGroup>
        <Checkbox
          id="ds-sf-semantic"
          checked={form.semantic}
          onCheckedChange={(on) => onForm({ ...form, semantic: on === true })}
        >
          Also sync semantic views (business metrics &amp; glossary)
        </Checkbox>
      </FormGroup>
      {refusal && (
        <>
          <Note
            tone="danger"
            heading={
              refusal.kind === 'repoint'
                ? 'This repoints a live data source'
                : 'Widen Snowflake access?'
            }
          >
            {refusal.text}
          </Note>
          <Checkbox
            id="ds-sf-confirm"
            checked={refusal.kind === 'repoint' ? confirm.repoint : confirm.widen}
            onCheckedChange={(on) =>
              onConfirm(
                refusal.kind === 'repoint'
                  ? { ...confirm, repoint: on === true }
                  : { ...confirm, widen: on === true },
              )
            }
          >
            {refusal.kind === 'repoint' ? 'Yes, repoint' : 'Yes, widen access'}
          </Checkbox>
        </>
      )}
      <Note tone="neutral" heading="Live or saved queries, cost-guarded">
        Tables you add here can be live queries (every query runs in Snowflake) or saved queries (a
        scheduled copy to parquet). For custom SQL or partitioning, use{' '}
        <AppLink href="/admin/tables">Tables</AppLink>.
      </Note>
    </>
  )
}

const MANUAL_COLUMNS: EditableColumn[] = [
  { id: 'schema', kind: 'text', header: 'Schema', placeholder: 'e.g. PUBLIC' },
  { id: 'table', kind: 'text', header: 'Table', placeholder: 'e.g. ORDERS' },
  {
    id: 'mode',
    kind: 'choice',
    header: 'Query as',
    options: SF_MODES.map((m) => ({ value: m.value, label: m.label })),
  },
]

export interface SnowflakeTablesBodyProps {
  listing: { data: SourceTablesListing | undefined; isPending: boolean; error: Error | null }
  semanticNote: SemanticNote | null
  load: (trail: readonly TreeNode[]) => Promise<TreeNode[]>
  search: (term: string, within?: string) => Promise<{ node: TreeNode; path: string }[]>
  selected: ReadonlySet<string>
  onToggle: (pick: TreePick, on: boolean) => Promise<void>
  rowExtra: (pick: TreePick, checked: boolean) => ReactNode
  rows: readonly SfRow[]
  newRowKey: () => string
  onRows: (rows: SfRow[]) => void
}

export function SnowflakeTablesBody({
  listing,
  semanticNote,
  load,
  search,
  selected,
  onToggle,
  rowExtra,
  rows,
  newRowKey,
  onRows,
}: SnowflakeTablesBodyProps) {
  const shown = useKeyedRows(rows, (r) => r.key)
  const live = new Map(rows.map((r) => [r.key, r]))
  const empty = listing.data && listing.data.schemas.every((s) => s.tables.length === 0)
  return (
    <>
      <p>Pick the Snowflake tables to register, or name one by hand if it is not listed.</p>
      {semanticNote && <Note tone={semanticNote.tone}>{semanticNote.text}</Note>}
      {listing.isPending ? (
        <StateView state="loading" message="Listing tables in the configured Snowflake account…" />
      ) : listing.error ? (
        <Note tone="danger" heading="Could not list the Snowflake tables">
          {`${humanError(listing.error)} Go Back to fix the connection, or name the tables by hand below.`}
        </Note>
      ) : empty ? (
        <StateView
          state="empty"
          message="No tables are visible to the configured Snowflake user. Name a table by hand below, or check the user's grants."
        />
      ) : listing.data ? (
        <>
          <TreePicker
            label="Snowflake tables to register"
            rootLabel="Schemas"
            noun={{ one: 'table', other: 'tables' }}
            load={load}
            search={{
              modes: [{ value: 'name', label: 'Name' }],
              minLength: 1,
              run: async (term, _mode, trail) => ({ matches: await search(term, trail[0]?.id) }),
            }}
            selected={selected}
            onToggle={onToggle}
            rowExtra={rowExtra}
          />
          <p>
            Database <code>{listing.data.database}</code>
          </p>
        </>
      ) : null}
      <SidePanelSection
        title="Not listed?"
        description="Name a table by hand: schema and table, one per row."
      >
        <EditableRows<SfRow>
          label="Snowflake tables named by hand"
          rows={shown}
          rowKey={(r) => r.key}
          rowLabel={(r) => {
            const row = live.get(r.key) ?? r
            return row.table || row.schema || 'new row'
          }}
          columns={MANUAL_COLUMNS}
          initial={(r) => {
            const row = live.get(r.key) ?? r
            return { schema: row.schema, table: row.table, mode: row.mode }
          }}
          add={{
            label: 'Add another table',
            create: () => ({ key: newRowKey(), schema: '', table: '', mode: 'remote' }),
          }}
          removable
          empty="No tables named by hand."
          onChange={(entries) =>
            onRows(
              entries.map(({ row, values }) => ({
                key: row.key,
                schema: values.schema ?? '',
                table: values.table ?? '',
                mode: values.mode || 'remote',
              })),
            )
          }
        />
      </SidePanelSection>
    </>
  )
}
