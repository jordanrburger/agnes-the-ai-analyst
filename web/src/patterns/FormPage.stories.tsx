import { Button } from '@keboola/design'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { useCallback, useState } from 'react'
import { expect, fn, userEvent, waitFor, within } from 'storybook/test'
import {
  DialogShell,
  EditableRows,
  Note,
  StateView,
  type EditableRowEntry,
  type QueryLike,
} from '.'
import {
  failed,
  loaded,
  NAME_TAKEN,
  PACKAGE_SETTINGS,
  pending,
  SAVE_FAILED,
  SERVER_ERROR,
  type PackageSettings,
} from './fixtures/archetypes'
import {
  FormPage,
  useFormSections,
  type FormPageTabs,
  type FormPageSection,
  type FormSection,
  type FormValues,
  type TestResult,
} from './FormPage'

interface PackageSettingsPageProps {
  query: QueryLike<PackageSettings>
  onSaveGeneral: (values: FormValues) => Promise<unknown>
  onSaveSync: (values: FormValues) => Promise<unknown>
  onSaveWarehouse: (values: FormValues) => Promise<unknown>
  onTestWarehouse: (values: FormValues) => Promise<TestResult>
  onArchive: () => Promise<unknown>
  tabs?: FormPageTabs<PackageSettings>
}

function PackageSettingsPage({
  query,
  onSaveGeneral,
  onSaveSync,
  onSaveWarehouse,
  onTestWarehouse,
  onArchive,
  tabs,
}: PackageSettingsPageProps) {
  return (
    <FormPage<PackageSettings>
      query={query}
      tabs={tabs}
      header={(s) => ({
        eyebrow: 'Data package',
        title: `${s.name} settings`,
        back: { href: '#', label: s.name },
      })}
      notes={() => <Note tone="neutral">Changes apply from the next scheduled sync.</Note>}
      sections={(s): FormSection[] => [
        {
          id: 'general',
          title: 'General',
          description: 'How the package appears in the catalog.',
          fields: [
            { kind: 'text', name: 'name', label: 'Name', required: true },
            {
              kind: 'multiline',
              name: 'description',
              label: 'Description',
              minRows: 4,
              action: {
                label: 'Use template',
                run: () => Promise.resolve('Shared dashboards for the analytics team.'),
              },
            },
            {
              kind: 'text',
              name: 'contact',
              label: 'Contact email',
              placeholder: 'name@example.com',
              help: 'Shown to analysts who ask for access.',
            },
          ],
          values: { name: s.name, description: s.description, contact: s.contact },
          onSubmit: onSaveGeneral,
        },
        {
          id: 'sync',
          title: 'Sync',
          description: 'When the package tables refresh on analyst laptops.',
          fields: [
            {
              kind: 'toggle',
              name: 'autoSync',
              label: 'Sync automatically',
              help: 'Pull fresh data at every session start.',
            },
            {
              kind: 'number',
              name: 'refreshHours',
              label: 'Refresh every (hours)',
              min: 1,
              max: 24,
            },
            { kind: 'number', name: 'retentionDays', label: 'Keep history (days)', min: 1 },
          ],
          values: {
            autoSync: s.autoSync,
            refreshHours: s.refreshHours,
            retentionDays: s.retentionDays,
          },
          submitLabel: 'Save sync settings',
          onSubmit: onSaveSync,
        },
        {
          id: 'warehouse',
          title: 'Warehouse connection',
          description: 'Credentials the server uses to refresh this package.',
          badges: <span>Token stored</span>,
          intro: <p>Analysts never see these values.</p>,
          fields: [
            { kind: 'readonly', name: 'project', label: 'Project', value: 'analytics-prod' },
            {
              kind: 'select',
              name: 'region',
              label: 'Region',
              options: [
                { value: 'eu', label: 'Europe' },
                { value: 'us', label: 'United States' },
                { value: 'ap', label: 'Asia Pacific', unavailable: 'Not offered on this plan' },
              ],
            },
            { kind: 'secret', name: 'token', label: 'Access token', state: 'set' },
            {
              kind: 'secret',
              name: 'serviceAccount',
              label: 'Service account JSON',
              state: 'unset',
              input: 'multiline',
              placeholder: '{"type": "service_account", ...}',
            },
            {
              kind: 'secret',
              name: 'signingKey',
              label: 'Signing key',
              state: 'pinned',
              pinned: 'Set on the server by the operator',
            },
          ],
          values: { region: 'eu' },
          submitLabel: 'Save connection',
          test: { label: 'Test connection', run: onTestWarehouse },
          onSubmit: onSaveWarehouse,
        },
      ]}
      danger={(s) => [
        {
          id: 'archive',
          title: 'Archive this package',
          description: 'Groups lose access to its tables. The tables stay registered.',
          actionLabel: 'Archive',
          confirmTitle: `Archive ${s.name}?`,
          confirmBody: 'You can restore an archived package later.',
          confirmLabel: 'Archive',
          busyLabel: 'Archiving…',
          onConfirm: onArchive,
        },
      ]}
      loading={<StateView state="loading" message="Loading settings…" />}
      failed={<StateView state="failed" message="Could not load the settings." />}
    />
  )
}

const saveSource = fn((_values: FormValues) => Promise.resolve())

function SourceSettingsPage() {
  return (
    <FormPage<PackageSettings>
      query={loaded(PACKAGE_SETTINGS)}
      header={() => ({ eyebrow: 'MCP source', title: 'Edit source' })}
      sections={(): FormSection[] => [
        {
          id: 'source',
          title: 'Source',
          description: 'How Agnes reaches the server.',
          fields: [
            {
              kind: 'text',
              name: 'slug',
              label: 'Slug',
              required: true,
              maxLength: 64,
              pattern: {
                regex: '^[a-z][a-z0-9-]{0,63}$',
                message: 'Start with a letter; use lowercase letters, digits and dashes.',
              },
              help: (values) => `Tools appear as mcp__${String(values.slug ?? '')}__<tool>.`,
            },
            { kind: 'multiline', name: 'summary', label: 'Summary', maxLength: 280, minRows: 3 },
            {
              kind: 'select',
              name: 'transport',
              label: 'Transport',
              options: [
                { value: 'stdio', label: 'Local process (stdio)' },
                { value: 'http', label: 'Streamable HTTP' },
                {
                  value: 'sse',
                  label: 'Server-sent events',
                  hint: 'Needs an approval before it runs.',
                },
              ],
              loading: false,
            },
            {
              kind: 'text',
              name: 'command',
              label: 'Command',
              visibleWhen: (values) => values.transport === 'stdio',
            },
            {
              kind: 'text',
              name: 'args',
              label: 'Arguments',
              visibleWhen: (values) => values.transport === 'stdio',
            },
            {
              kind: 'text',
              name: 'url',
              label: 'URL',
              placeholder: 'https://mcp.example.com',
              visibleWhen: (values) => values.transport === 'http' || values.transport === 'sse',
            },
            {
              kind: 'file',
              name: 'icon',
              label: 'Icon',
              accept: { 'image/png': ['.png'], 'image/svg+xml': ['.svg'] },
              maxSize: 512 * 1024,
              current: 'warehouse.png',
            },
          ],
          values: {
            slug: 'warehouse',
            summary: 'Read-only access to the analytics warehouse.',
            transport: 'stdio',
            command: 'npx',
            args: '-y @example/warehouse-mcp',
            url: '',
          },
          onSubmit: saveSource,
        },
      ]}
      loading={<StateView state="loading" message="Loading source…" />}
      failed={<StateView state="failed" message="Could not load the source." />}
    />
  )
}

interface EntityType {
  name: string
  description: string
}

const ENTITY_TYPES: EntityType[] = [
  { name: 'Customer', description: 'A company that buys from us.' },
  { name: 'Order', description: 'One purchase by a customer.' },
]

const saveEntityTypes = fn((_entries: EditableRowEntry<EntityType>[]) => Promise.resolve())

function OntologyDraftPage() {
  return (
    <FormPage<EntityType[]>
      query={loaded(ENTITY_TYPES)}
      header={() => ({ eyebrow: 'Ontology', title: 'Sales draft' })}
      sections={(types): FormPageSection[] => [
        {
          id: 'entity-types',
          title: 'Entity types',
          description: 'The kinds of things the ontology describes.',
          body: (onDirtyChange) => (
            <EditableRows<EntityType>
              label="Entity types"
              rows={types}
              rowKey={(type) => type.name}
              rowLabel={(type) => type.name}
              describe={{ header: 'Type', cell: (type) => type.name }}
              columns={[{ id: 'description', header: 'Description', kind: 'text' }]}
              initial={(type) => ({ description: type.description })}
              submitLabel="Save draft"
              onSubmit={saveEntityTypes}
              onDirtyChange={onDirtyChange}
            />
          ),
        },
      ]}
      loading={<StateView state="loading" message="Loading draft…" />}
      failed={<StateView state="failed" message="Could not load the draft." />}
    />
  )
}

function InlineSavePage({ onSave }: { onSave: (values: FormValues) => Promise<unknown> }) {
  return (
    <FormPage<PackageSettings>
      query={loaded(PACKAGE_SETTINGS)}
      header={(s) => ({ eyebrow: 'Data package', title: `${s.name} settings` })}
      sections={(s): FormSection[] => [
        {
          id: 'contact',
          title: 'Contact',
          description: 'Who analysts ask for access.',
          inlineSubmit: true,
          fields: [{ kind: 'text', name: 'contact', label: 'Contact email' }],
          values: { contact: s.contact },
          onSubmit: onSave,
        },
      ]}
      loading={<StateView state="loading" message="Loading settings…" />}
      failed={<StateView state="failed" message="Could not load the settings." />}
    />
  )
}

const meta = {
  title: 'Archetypes/FormPage',
  component: PackageSettingsPage,
  parameters: { chrome: 'admin' },
  args: {
    query: loaded(PACKAGE_SETTINGS),
    onSaveGeneral: fn(() => Promise.resolve()),
    onSaveSync: fn(() => Promise.resolve()),
    onSaveWarehouse: fn(() => Promise.resolve()),
    onTestWarehouse: fn(() => Promise.resolve({ ok: true, message: 'Connected in 412 ms' })),
    onArchive: fn(() => Promise.resolve()),
  },
} satisfies Meta<typeof PackageSettingsPage>

export default meta
type Story = StoryObj<typeof meta>

export const Populated: Story = {}

export const WithTabs: Story = {
  args: {
    tabs: {
      label: 'Package settings and usage',
      form: { id: 'settings', title: 'Settings' },
      others: (s) => [
        {
          id: 'usage',
          title: 'Usage',
          content: <Note tone="neutral">{`${s.name} was pulled 42 times this week.`}</Note>,
        },
      ],
    },
  },
}

export const Loading: Story = {
  args: { query: pending() },
}

export const Failed: Story = {
  args: { query: failed(SERVER_ERROR) },
}

export const DirtySection: Story = {
  play: async ({ canvasElement }) => {
    const general = within(within(canvasElement).getByRole('form', { name: 'General' }))
    const description = general.getByRole('textbox', { name: /^Description/ })
    await userEvent.clear(description)
    await userEvent.type(description, 'Orders and refunds, refreshed every six hours.')
    await expect(description).toHaveValue('Orders and refunds, refreshed every six hours.')
  },
}

export const ServerFieldError: Story = {
  args: { onSaveGeneral: fn(() => Promise.reject(NAME_TAKEN)) },
  play: async ({ canvasElement, args }) => {
    const general = within(within(canvasElement).getByRole('form', { name: 'General' }))
    const name = general.getByRole('textbox', { name: /^Name/ })
    await userEvent.clear(name)
    await userEvent.type(name, 'Marketing analytics')
    await userEvent.click(general.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(args.onSaveGeneral).toHaveBeenCalled())
    await expect(
      await general.findByText('A data package with this name already exists.'),
    ).toBeVisible()
  },
}

export const SectionSubmitError: Story = {
  args: { onSaveSync: fn(() => Promise.reject(SAVE_FAILED)) },
  play: async ({ canvasElement }) => {
    const sync = within(within(canvasElement).getByRole('form', { name: 'Sync' }))
    await userEvent.click(sync.getByRole('switch', { name: /Sync automatically/ }))
    await userEvent.click(sync.getByRole('button', { name: 'Save sync settings' }))
    await expect(await sync.findByText(SAVE_FAILED.message)).toBeVisible()
  },
}

export const DangerConfirmOpen: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(canvas.getByRole('button', { name: 'Archive' }))
    await within(document.body).findByRole('dialog', { name: 'Archive Sales orders?' })
  },
}

export const SecretSaved: Story = {
  play: async ({ canvasElement, args }) => {
    const warehouse = within(
      within(canvasElement).getByRole('form', { name: 'Warehouse connection' }),
    )
    const token = warehouse.getByLabelText(/^Access token/)
    await userEvent.type(token, 'new-token')
    await userEvent.click(warehouse.getByRole('button', { name: 'Save connection' }))
    await waitFor(() =>
      expect(args.onSaveWarehouse).toHaveBeenCalledWith({ region: 'eu', token: 'new-token' }),
    )
    await waitFor(() => expect(token).toHaveValue(''))
  },
}

export const ConnectionTested: Story = {
  play: async ({ canvasElement }) => {
    const warehouse = within(
      within(canvasElement).getByRole('form', { name: 'Warehouse connection' }),
    )
    await userEvent.click(warehouse.getByRole('button', { name: 'Test connection' }))
    await expect(await warehouse.findByRole('status')).toHaveTextContent('Connected in 412 ms')
  },
}

export const FieldBehaviours: Story = {
  render: () => <SourceSettingsPage />,
  play: async ({ canvasElement }) => {
    const source = within(within(canvasElement).getByRole('form', { name: 'Source' }))
    const slug = source.getByRole('textbox', { name: /^Slug/ })
    await userEvent.type(slug, '-eu')
    await expect(source.getByText('12 / 64')).toBeVisible()
    await expect(source.getByText('Tools appear as mcp__warehouse-eu__<tool>.')).toBeVisible()
    await userEvent.click(source.getByRole('combobox', { name: /Transport/ }))
    await userEvent.click(
      await within(canvasElement.ownerDocument.body).findByRole('option', {
        name: 'Streamable HTTP',
      }),
    )
    const afterSelect = userEvent.setup({ pointerEventsCheck: 0 })
    const url = await source.findByLabelText(/^URL/)
    await expect(source.queryByLabelText(/^Command/)).toBeNull()
    await afterSelect.type(url, 'https://mcp.example.com')
    await afterSelect.click(source.getByRole('button', { name: 'Save', hidden: true }))
    await waitFor(() =>
      expect(saveSource).toHaveBeenCalledWith({
        slug: 'warehouse-eu',
        summary: 'Read-only access to the analytics warehouse.',
        transport: 'http',
        url: 'https://mcp.example.com',
      }),
    )
  },
}

export const FieldLimitExceeded: Story = {
  render: () => <SourceSettingsPage />,
  play: async ({ canvasElement }) => {
    const source = within(within(canvasElement).getByRole('form', { name: 'Source' }))
    const slug = source.getByRole('textbox', { name: /^Slug/ })
    await userEvent.clear(slug)
    await userEvent.type(slug, 'Warehouse')
    await userEvent.tab()
    await expect(
      await source.findByText('Start with a letter; use lowercase letters, digits and dashes.'),
    ).toBeVisible()
  },
}

export const PatternBody: Story = {
  render: () => <OntologyDraftPage />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    const description = canvas.getByRole('textbox', { name: 'Description for Order' })
    await userEvent.type(description, ' Paid or refunded.')
    await userEvent.click(canvas.getByRole('button', { name: 'Save draft' }))
    await waitFor(() =>
      expect(saveEntityTypes).toHaveBeenCalledWith([
        { row: ENTITY_TYPES[0], values: { description: 'A company that buys from us.' } },
        {
          row: ENTITY_TYPES[1],
          values: { description: 'One purchase by a customer. Paid or refunded.' },
        },
      ]),
    )
  },
}

const saveRetention = fn(async () => undefined)

function RetentionPage() {
  return (
    <FormPage<PackageSettings>
      query={loaded(PACKAGE_SETTINGS)}
      header={() => ({ eyebrow: 'Workspace', title: 'Retention' })}
      sections={(): FormSection[] => [
        {
          id: 'retention',
          title: 'Retention',
          fields: [{ kind: 'number', name: 'days', label: 'Keep runs for (days)', min: 0 }],
          values: { days: 30 },
          submitConfirm: (values) =>
            Number(values.days) === 0
              ? {
                  title: 'Delete runs right away?',
                  body: 'With 0 days, finished runs are deleted as soon as they end.',
                  label: 'Save anyway',
                  tone: 'danger',
                }
              : null,
          onSubmit: saveRetention,
        },
      ]}
      loading="Loading retention…"
    />
  )
}

export const ConfirmOnlySometimes: Story = {
  render: () => <RetentionPage />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    const days = canvas.getByRole('spinbutton', { name: /Keep runs for/ })
    await userEvent.clear(days)
    await userEvent.type(days, '7')
    await userEvent.click(canvas.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(saveRetention).toHaveBeenCalledWith({ days: 7 }))
  },
}

function EmbeddedHtmlDraft() {
  const forms = useFormSections()
  const [html, setHtml] = useState('<h1>Welcome</h1>')
  const [published, setPublished] = useState<string | null>(null)
  const [locked, setLocked] = useState(false)
  const updateHtml = useCallback((values: FormValues) => setHtml(String(values.html ?? '')), [])
  return (
    <DialogShell
      open
      title="Edit Page source"
      size="large"
      onDismiss={() => {}}
      actions={
        <>
          <Button variant="secondary" onClick={() => setLocked((value) => !value)}>
            {locked ? 'Unlock editor' : 'Lock editor'}
          </Button>
          <Button
            variant="primary"
            disabled={locked || !html.trim()}
            onClick={() => setPublished(html)}
          >
            Publish page
          </Button>
        </>
      }
    >
      {forms.body(
        {
          id: 'embedded-html',
          title: 'HTML source',
          fields: [
            {
              kind: 'code',
              name: 'html',
              label: 'HTML source',
              mode: 'text/plain',
              inputLocked: locked,
            },
          ],
          values: { html },
          hideSubmit: true,
          onValuesChange: updateHtml,
          onSubmit: async () => {},
        },
        'page-draft',
      )}
      <Note tone="neutral">Current draft: {html.length} characters.</Note>
      {published !== null && <Note tone="neutral">Published source: {published}</Note>}
    </DialogShell>
  )
}

export const EmbeddedHtmlSource: Story = {
  render: () => <EmbeddedHtmlDraft />,
}

const CHECKED_YAML = 'workflow: Weekly Costs\ngoal: Tell finance about cost jumps\n'
const NO_PROBLEMS: readonly string[] = []

function CheckedDefinition() {
  const forms = useFormSections()
  const [text, setText] = useState(CHECKED_YAML)
  const problems = useCallback(
    (value: string): readonly string[] =>
      /^workflow: [a-z0-9-]+$/m.test(value)
        ? NO_PROBLEMS
        : ['Line 1 (workflow): the workflow name uses lowercase letters, digits and hyphens'],
    [],
  )
  const [shown, setShown] = useState(() => problems(CHECKED_YAML))
  const update = useCallback(
    (values: FormValues) => {
      const next = String(values.yaml ?? '')
      setText(next)
      setShown(problems(next))
    },
    [problems],
  )
  return forms.body(
    {
      id: 'checked-definition',
      title: 'Definition',
      fields: [
        {
          kind: 'code',
          name: 'yaml',
          label: 'Definition (YAML)',
          help: shown.length > 0 ? 'Fix these before saving:' : 'No problems found.',
          problems: shown,
          compareTo: CHECKED_YAML,
        },
      ],
      values: { yaml: CHECKED_YAML },
      hideSubmit: true,
      onValuesChange: update,
      onSubmit: async () => text,
    },
    'checked-definition',
  )
}

export const CodeProblems: Story = {
  render: () => <CheckedDefinition />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await waitFor(() => expect(canvas.getByRole('alert')).toHaveTextContent('Line 1 (workflow)'))
  },
}

const BUDGET_TOO_HIGH = ['The budget is at most 50 USD for this workflow.']

function CheckedStep() {
  const forms = useFormSections()
  const [shown, setShown] = useState<readonly string[]>(BUDGET_TOO_HIGH)
  const check = useCallback((values: FormValues) => {
    const usd = typeof values.usd === 'number' ? values.usd : 0
    setShown(usd > 50 ? BUDGET_TOO_HIGH : NO_PROBLEMS)
  }, [])
  return forms.body(
    {
      id: 'checked-step',
      title: 'Step',
      fields: [
        { kind: 'text', name: 'title', label: 'Title', maxLength: 80 },
        {
          kind: 'number',
          name: 'usd',
          label: 'Budget (USD)',
          help: 'The most this step may spend.',
          problems: shown,
        },
      ],
      values: { title: 'Draft summary', usd: 80 },
      hideSubmit: true,
      onValuesChange: check,
      onSubmit: async () => {},
    },
    'checked-step',
  )
}

export const FieldProblems: Story = {
  render: () => <CheckedStep />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await waitFor(() =>
      expect(canvas.getByText('The budget is at most 50 USD for this workflow.')).toBeVisible(),
    )
  },
}

interface Synonym {
  key: string
  word: string
}

function SynonymsField({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  const [rows] = useState<Synonym[]>(() =>
    value
      .split(',')
      .map((word) => word.trim())
      .filter(Boolean)
      .map((word, index) => ({ key: `s${index}`, word })),
  )
  return (
    <EditableRows<Synonym>
      label="Synonyms"
      rows={rows}
      rowKey={(row) => row.key}
      rowLabel={(row) => row.word || 'new synonym'}
      columns={[{ id: 'word', header: 'Synonym', kind: 'text' }]}
      initial={(row) => ({ word: row.word })}
      add={{ label: 'Add synonym', create: () => ({ key: `s${Date.now()}`, word: '' }) }}
      removable
      onChange={(entries: EditableRowEntry<Synonym>[]) =>
        onChange(
          entries
            .map((entry) => entry.values.word ?? '')
            .filter(Boolean)
            .join(', '),
        )
      }
    />
  )
}

function CustomFieldPage() {
  return (
    <FormPage<{ synonyms: string }>
      query={loaded({ synonyms: 'revenue, turnover' })}
      header={() => ({ eyebrow: 'Glossary', title: 'Revenue' })}
      sections={(term): FormSection[] => [
        {
          id: 'term',
          title: 'Term',
          fields: [
            {
              kind: 'custom',
              name: 'synonyms',
              label: 'Synonyms',
              help: 'Saved as one comma-separated value, like any other field.',
              render: (field) => <SynonymsField value={field.value} onChange={field.onChange} />,
            },
          ],
          values: { synonyms: term.synonyms },
          onSubmit: async () => {},
        },
      ]}
      loading={<StateView state="loading" message="Loading term…" />}
      failed={<StateView state="failed" message="Could not load the term." />}
    />
  )
}

export const CustomField: Story = {
  render: () => <CustomFieldPage />,
}

function ChoiceFieldPage({ onSubmit }: { onSubmit: (values: FormValues) => Promise<void> }) {
  return (
    <FormPage<{ id: string }>
      query={loaded({ id: 'r1' })}
      header={() => ({ eyebrow: 'Contradiction', title: 'Which is right about “Churn”?' })}
      sections={(): FormSection[] => [
        {
          id: 'settle',
          title: 'Settle it',
          fields: [
            {
              kind: 'choice',
              name: 'pick',
              label: 'Which statement is right',
              required: true,
              requiredMessage: 'Pick one of the two statements.',
              layout: 'columns',
              options: [
                {
                  value: 'current',
                  label: 'In the Brain now',
                  body: 'Monthly churn is churned subscribers divided by active subscribers at the start of the month.',
                  meta: 'Taught by Petr Svoboda',
                },
                {
                  value: 'new',
                  label: 'New, from Jana Nováková',
                  body: 'Churn is counted from the contract date, not from the start of the month.',
                  meta: 'Said 2 days ago',
                },
              ],
            },
          ],
          values: { pick: '' },
          submitLabel: 'Confirm',
          onSubmit,
        },
      ]}
      loading="Loading the request"
      failed={<StateView state="failed" message="Could not load the request." />}
    />
  )
}

const choiceSubmitted = fn(async (_values: FormValues) => {})

export const ChoiceField: Story = {
  render: () => <ChoiceFieldPage onSubmit={choiceSubmitted} />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    choiceSubmitted.mockClear()
    await userEvent.click(await canvas.findByRole('button', { name: 'Confirm' }))
    await canvas.findByText('Pick one of the two statements.')
    await expect(choiceSubmitted).not.toHaveBeenCalled()
    await userEvent.click(canvas.getByRole('radio', { name: /New, from Jana/ }))
    await userEvent.click(canvas.getByRole('button', { name: 'Confirm' }))
    await waitFor(() =>
      expect(choiceSubmitted).toHaveBeenCalledWith(expect.objectContaining({ pick: 'new' })),
    )
  },
}

const DATASETS = ['analytics', 'finance', 'marketing']
const TABLES: Record<string, string[]> = { analytics: ['events', 'sessions'], finance: ['orders'] }

function SuggestionsPage() {
  return (
    <FormPage<{ dataset: string; table: string }>
      query={loaded({ dataset: 'analytics', table: '' })}
      header={() => ({ eyebrow: 'Table', title: 'events' })}
      sections={(row): FormSection[] => [
        {
          id: 'source',
          title: 'Source',
          fields: [
            {
              kind: 'text',
              name: 'dataset',
              label: 'Dataset',
              placeholder: 'e.g. analytics',
              suggest: {
                label: 'Discover',
                busyLabel: 'Discovering…',
                load: async () => DATASETS.map((value) => ({ value })),
                loaded: (count) => `Loaded ${count} datasets`,
                empty: () => 'No datasets. Type the dataset name instead.',
              },
            },
            {
              kind: 'text',
              name: 'table',
              label: 'Source table / view',
              placeholder: 'e.g. orders',
              suggest: {
                label: 'List tables',
                busyLabel: 'Listing…',
                unavailable: (v) =>
                  String(v.dataset ?? '').trim() ? null : 'Fill in the dataset first.',
                load: async (v) =>
                  (TABLES[String(v.dataset)] ?? []).map((value) => ({
                    value,
                    label: `${value} (TABLE)`,
                  })),
                loaded: (count) => `Loaded ${count} tables`,
                empty: (v) => `No tables in ${String(v.dataset)}. Type the table name.`,
                dependsOn: ['dataset'],
              },
            },
          ],
          values: { dataset: row.dataset, table: row.table },
          onSubmit: async () => {},
        },
      ]}
      loading={<StateView state="loading" message="Loading table…" />}
      failed={<StateView state="failed" message="Could not load the table." />}
    />
  )
}

export const TextSuggestions: Story = {
  render: () => <SuggestionsPage />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(await canvas.findByRole('button', { name: 'List tables' }))
    const table = canvas.getByLabelText('Source table / view')
    await waitFor(() =>
      expect(document.getElementById(table.getAttribute('list') ?? '')?.children).toHaveLength(2),
    )
  },
}

export const InlineSave: Story = {
  render: () => <InlineSavePage onSave={() => Promise.resolve()} />,
  play: async ({ canvasElement }) => {
    const contact = within(within(canvasElement).getByRole('form', { name: 'Contact' }))
    const field = contact.getByRole('textbox', { name: /^Contact email/ })
    await userEvent.clear(field)
    await userEvent.type(field, 'data@example.com')
    await expect(contact.getByRole('button', { name: 'Save' })).toBeEnabled()
  },
}

function CollapsedSectionPage() {
  return (
    <FormPage<PackageSettings>
      query={loaded(PACKAGE_SETTINGS)}
      header={() => ({ title: 'Package settings' })}
      sections={() => [
        {
          id: 'advanced',
          title: 'Advanced',
          collapsible: 'closed',
          fields: [{ kind: 'text', name: 'prefix', label: 'Table prefix' }],
          values: { prefix: '' },
          onSubmit: () => Promise.resolve(),
        },
      ]}
      loading="Loading settings…"
    />
  )
}

export const CollapsedSection: Story = {
  render: () => <CollapsedSectionPage />,
  play: async ({ canvasElement }) => {
    const page = within(canvasElement)
    await userEvent.click(page.getByRole('button', { name: 'Advanced' }))
    await expect(page.getByRole('textbox', { name: /^Table prefix/ })).toBeVisible()
  },
}

export const FilterWhileEditing: Story = {
  render: () => (
    <FormPage<PackageSettings>
      query={loaded(PACKAGE_SETTINGS)}
      header={() => ({ title: 'Package settings' })}
      viewParams={['q']}
      sections={() => [
        {
          id: 'general',
          title: 'General',
          fields: [{ kind: 'text', name: 'prefix', label: 'Table prefix' }],
          values: { prefix: '' },
          onSubmit: () => Promise.resolve(),
        },
      ]}
      loading="Loading settings…"
    />
  ),
}
