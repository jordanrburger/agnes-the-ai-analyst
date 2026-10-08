import type { Meta, StoryObj } from '@storybook/react-vite'
import { expect, fn, userEvent, waitFor, within } from 'storybook/test'
import { Note, StateView, type QueryLike } from '.'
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
import { FormPage, type FormSection, type FormValues, type TestResult } from './FormPage'

interface PackageSettingsPageProps {
  query: QueryLike<PackageSettings>
  onSaveGeneral: (values: FormValues) => Promise<unknown>
  onSaveSync: (values: FormValues) => Promise<unknown>
  onSaveWarehouse: (values: FormValues) => Promise<unknown>
  onTestWarehouse: (values: FormValues) => Promise<TestResult>
  onArchive: () => Promise<unknown>
}

function PackageSettingsPage({
  query,
  onSaveGeneral,
  onSaveSync,
  onSaveWarehouse,
  onTestWarehouse,
  onArchive,
}: PackageSettingsPageProps) {
  return (
    <FormPage<PackageSettings>
      query={query}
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
    const dialog = await canvas.findByRole('dialog', { name: 'Archive Sales orders?' })
    await waitFor(() => expect(dialog).toHaveClass('is-open'))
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
