import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  Outlet,
  RouterProvider,
} from '@tanstack/react-router'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState, type ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../api/errors'
import { DetailPage } from './DetailPage'
import {
  FormPage,
  useFormSections,
  type DangerAction,
  type FormPageProps,
  type FormSection,
} from './FormPage'
import type { QueryLike } from './IndexPage'

interface Settings {
  name: string
  limit: number
  notes: string
  enabled: boolean
}

const SETTINGS: Settings = { name: 'Acme', limit: 5, notes: 'hello', enabled: false }

function section(onSubmit: FormSection['onSubmit'], data: Settings = SETTINGS): FormSection {
  return {
    id: 'general',
    title: 'General',
    description: 'Basic settings',
    fields: [
      { kind: 'text', name: 'name', label: 'Name', required: true },
      { kind: 'number', name: 'limit', label: 'Limit', min: 1 },
      { kind: 'multiline', name: 'notes', label: 'Notes' },
      { kind: 'toggle', name: 'enabled', label: 'Enabled', help: 'Turn the feature on' },
    ],
    values: { ...data },
    onSubmit,
  }
}

function props(
  overrides: Partial<FormPageProps<Settings>> = {},
  query: QueryLike<Settings> = { isPending: false, isError: false, data: SETTINGS },
): FormPageProps<Settings> {
  return {
    query,
    header: () => ({ title: 'Settings' }),
    sections: () => [section(vi.fn().mockResolvedValue(undefined))],
    loading: <p>Loading settings…</p>,
    failed: <p>Failed to load</p>,
    ...overrides,
  }
}

function renderPage(pageProps: FormPageProps<Settings>) {
  return renderRoute(() => <FormPage {...pageProps} />)
}

function renderRoute(page: () => ReactNode) {
  const history = createMemoryHistory({ initialEntries: ['/'] })
  const rootRoute = createRootRoute({
    component: () => (
      <>
        <button type="button" onClick={() => history.push('/elsewhere')}>
          Go elsewhere
        </button>
        <Outlet />
      </>
    ),
  })
  const pageRoute = createRoute({
    getParentRoute: () => rootRoute,
    path: '/',
    component: page,
  })
  const elsewhereRoute = createRoute({
    getParentRoute: () => rootRoute,
    path: '/elsewhere',
    component: () => <p>Somewhere else</p>,
  })
  const router = createRouter({
    routeTree: rootRoute.addChildren([pageRoute, elsewhereRoute]),
    history,
  })
  render(<RouterProvider router={router} />)
  return router
}

describe('FormPage — states', () => {
  it('renders only the loading node while pending', async () => {
    renderPage(props({}, { isPending: true, isError: false }))
    expect(await screen.findByText('Loading settings…')).toBeInTheDocument()
    expect(screen.queryByRole('form', { name: 'General' })).toBeNull()
  })

  it('renders the failed node on error', async () => {
    renderPage(props({}, { isPending: false, isError: true, error: new ApiError('boom', 500) }))
    expect(await screen.findByText('Failed to load')).toBeInTheDocument()
  })
})

describe('FormPage — sections', () => {
  it('renders the header, the section card and every labelled field', async () => {
    renderPage(props())
    expect(await screen.findByRole('heading', { name: 'Settings' })).toBeInTheDocument()
    const form = screen.getByRole('form', { name: 'General' })
    expect(within(form).getByLabelText(/Name/)).toHaveValue('Acme')
    expect(within(form).getByLabelText('Limit')).toHaveValue(5)
    expect(within(form).getByLabelText('Notes')).toHaveValue('hello')
    expect(within(form).getByRole('switch', { name: /Enabled/ })).not.toBeChecked()
    expect(screen.getByText('Basic settings')).toBeInTheDocument()
    expect(screen.getByText('Turn the feature on')).toBeInTheDocument()
  })

  it('names each section’s field by its own label when sections share field names', async () => {
    const prompt = (id: string, title: string): FormSection => ({
      id,
      title,
      fields: [
        { kind: 'code', name: 'content', label: `${title} prompt` },
        { kind: 'text', name: 'path', label: `${title} path` },
      ],
      values: { content: `${id} text`, path: `${id}.md` },
      onSubmit: vi.fn().mockResolvedValue(undefined),
    })
    renderPage(props({ sections: () => [prompt('setup', 'Setup'), prompt('install', 'Install')] }))
    const install = await screen.findByRole('form', { name: 'Install' })
    expect(within(install).getByLabelText('Install path')).toHaveValue('install.md')
    expect(
      await within(install).findByRole('textbox', { name: 'Install prompt' }),
    ).toHaveTextContent('install text')
  })

  it('submits the edited values and treats them as the new baseline', async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn().mockResolvedValue(undefined)
    renderPage(props({ sections: () => [section(onSubmit)] }))
    await user.click(await screen.findByRole('switch', { name: /Enabled/ }))
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(onSubmit).toHaveBeenCalledWith({ ...SETTINGS, enabled: true }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled())
    expect(screen.getByRole('switch', { name: /Enabled/ })).toBeChecked()
    await user.click(screen.getByRole('button', { name: 'Go elsewhere' }))
    expect(await screen.findByText('Somewhere else')).toBeInTheDocument()
  })

  it('starts over from the section values when a save bumps its revision', async () => {
    const user = userEvent.setup()
    function Restarting() {
      const [submitted, setSubmitted] = useState(0)
      return (
        <FormPage
          {...props({
            sections: () => [
              {
                ...section(async () => {
                  setSubmitted((count) => count + 1)
                }),
                revision: String(submitted),
              },
            ],
          })}
        />
      )
    }
    renderRoute(() => <Restarting />)
    const name = await screen.findByLabelText(/Name/)
    await user.type(name, ' Ltd')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(screen.getByLabelText(/Name/)).toHaveValue('Acme'))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled())
    expect(screen.getByLabelText(/Name/)).toHaveValue('Acme')
  })

  it('shows the value the server stored when it arrives before the save resolves', async () => {
    const user = userEvent.setup()
    function Normalizing() {
      const [data, setData] = useState(SETTINGS)
      return (
        <FormPage
          {...props({
            sections: () => [
              section(async (values) => {
                setData({ ...data, name: String(values.name).toUpperCase() })
                await new Promise((resolve) => setTimeout(resolve, 0))
              }, data),
            ],
          })}
        />
      )
    }
    renderRoute(() => <Normalizing />)
    const name = await screen.findByLabelText(/Name/)
    await user.type(name, ' Ltd')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled())
    expect(screen.getByLabelText(/Name/)).toHaveValue('ACME LTD')
  })

  it('keeps edits made while a save is in flight, still marked unsaved', async () => {
    const user = userEvent.setup()
    let finish: () => void = () => {}
    const onSubmit = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          finish = resolve
        }),
    )
    renderPage(props({ sections: () => [section(onSubmit)] }))
    const name = await screen.findByLabelText(/Name/)
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1))
    await user.type(name, ' Ltd')
    finish()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled())
    expect(name).toHaveValue('Acme Ltd')
    await user.click(screen.getByRole('button', { name: 'Go elsewhere' }))
    expect(await screen.findByRole('dialog', { name: 'Leave with unsaved changes?' })).toBeVisible()
  })

  it('maps a 422 field error onto the field it names', async () => {
    const user = userEvent.setup()
    const onSubmit = vi
      .fn()
      .mockRejectedValue(
        new ApiError('invalid', 422, [{ field: 'name', message: 'Name is taken' }]),
      )
    renderPage(props({ sections: () => [section(onSubmit)] }))
    await user.click(await screen.findByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Name is taken')).toBeInTheDocument()
    expect(screen.queryByText('invalid')).toBeNull()
  })

  it('shows a section-level alert for an error no field claims', async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn().mockRejectedValue(new ApiError('Server exploded', 500))
    renderPage(props({ sections: () => [section(onSubmit)] }))
    await user.click(await screen.findByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Server exploded')).toBeInTheDocument()
  })

  it('keeps the section-level alert when some field errors name unknown fields', async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn().mockRejectedValue(
      new ApiError('Body is invalid', 422, [
        { field: 'name', message: 'Name is taken' },
        { field: 'ghost', message: 'Ghost field' },
      ]),
    )
    renderPage(props({ sections: () => [section(onSubmit)] }))
    await user.click(await screen.findByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Name is taken')).toBeInTheDocument()
    expect(screen.getByText('Body is invalid')).toBeInTheDocument()
  })
})

describe('FormPage — field actions', () => {
  function withAction(run: () => Promise<string | null>): FormSection {
    const base = section(vi.fn().mockResolvedValue(undefined))
    return {
      ...base,
      fields: base.fields.map((f) =>
        f.kind === 'multiline' ? { ...f, minRows: 8, action: { label: 'Fill notes', run } } : f,
      ),
    }
  }

  it('sets the field to what the action returns and marks it unsaved', async () => {
    const user = userEvent.setup()
    renderPage(props({ sections: () => [withAction(() => Promise.resolve('from action'))] }))
    await user.click(await screen.findByRole('button', { name: 'Fill notes' }))
    await waitFor(() => expect(screen.getByLabelText('Notes')).toHaveValue('from action'))
    await user.click(screen.getByRole('button', { name: 'Go elsewhere' }))
    expect(
      await screen.findByRole('dialog', { name: 'Leave with unsaved changes?' }),
    ).toBeInTheDocument()
  })

  it('leaves the field untouched when the action returns null', async () => {
    const user = userEvent.setup()
    const run = vi.fn(() => Promise.resolve(null))
    renderPage(props({ sections: () => [withAction(run)] }))
    await user.click(await screen.findByRole('button', { name: 'Fill notes' }))
    await waitFor(() => expect(run).toHaveBeenCalledTimes(1))
    expect(screen.getByLabelText('Notes')).toHaveValue('hello')
  })
})

describe('FormPage — leave guard', () => {
  it('asks before leaving with unsaved changes and stays on cancel', async () => {
    const user = userEvent.setup()
    renderPage(props())
    await user.click(await screen.findByRole('switch', { name: /Enabled/ }))
    await user.click(screen.getByRole('button', { name: 'Go elsewhere' }))
    const dialog = await screen.findByRole('dialog', { name: 'Leave with unsaved changes?' })
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(dialog).not.toBeInTheDocument())
    expect(screen.queryByText('Somewhere else')).toBeNull()
  })

  it('leaves when the user confirms', async () => {
    const user = userEvent.setup()
    renderPage(props())
    await user.click(await screen.findByRole('switch', { name: /Enabled/ }))
    await user.click(screen.getByRole('button', { name: 'Go elsewhere' }))
    const dialog = await screen.findByRole('dialog', { name: 'Leave with unsaved changes?' })
    await user.click(within(dialog).getByRole('button', { name: 'Leave' }))
    expect(await screen.findByText('Somewhere else')).toBeInTheDocument()
  })

  it('asks before leaving while a pattern section body has unsaved changes', async () => {
    const user = userEvent.setup()
    renderPage(
      props({
        sections: () => [
          {
            id: 'rows',
            title: 'Rows',
            intro: 'Edited together.',
            body: (onDirtyChange) => (
              <button type="button" onClick={() => onDirtyChange(true)}>
                Edit a row
              </button>
            ),
          },
        ],
      }),
    )
    expect(await screen.findByText('Edited together.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Edit a row' }))
    await user.click(screen.getByRole('button', { name: 'Go elsewhere' }))
    expect(await screen.findByRole('dialog', { name: 'Leave with unsaved changes?' })).toBeVisible()
  })

  it('does not block navigation when nothing changed', async () => {
    const user = userEvent.setup()
    renderPage(props())
    await user.click(await screen.findByRole('button', { name: 'Go elsewhere' }))
    expect(await screen.findByText('Somewhere else')).toBeInTheDocument()
  })
})

describe('FormPage — danger zone', () => {
  function reset(onConfirm: DangerAction['onConfirm']): DangerAction {
    return {
      id: 'reset',
      title: 'Reset settings',
      description: 'Restores every default.',
      actionLabel: 'Reset…',
      confirmTitle: 'Reset all settings?',
      confirmLabel: 'Reset',
      busyLabel: 'Resetting…',
      onConfirm,
    }
  }

  it('renders no danger zone without actions', async () => {
    renderPage(props())
    await screen.findByRole('form', { name: 'General' })
    expect(screen.queryByText('Danger zone')).toBeNull()
  })

  it('confirms before running the action', async () => {
    const user = userEvent.setup()
    const onConfirm = vi.fn().mockResolvedValue(undefined)
    renderPage(props({ danger: () => [reset(onConfirm)] }))
    expect(await screen.findByText('Danger zone')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Reset…' }))
    const dialog = screen.getByRole('dialog', { name: 'Reset all settings?' })
    expect(onConfirm).not.toHaveBeenCalled()
    await user.click(within(dialog).getByRole('button', { name: 'Reset' }))
    expect(onConfirm).toHaveBeenCalledTimes(1)
    await waitFor(() => expect(dialog).not.toBeInTheDocument())
  })

  it('ignores cancel while the action is running', async () => {
    const user = userEvent.setup()
    let finish: () => void = () => {}
    const onConfirm = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          finish = resolve
        }),
    )
    renderPage(props({ danger: () => [reset(onConfirm)] }))
    await user.click(await screen.findByRole('button', { name: 'Reset…' }))
    const dialog = screen.getByRole('dialog', { name: 'Reset all settings?' })
    await user.click(within(dialog).getByRole('button', { name: 'Reset' }))
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    expect(dialog).toBeInTheDocument()
    finish()
    await waitFor(() => expect(dialog).not.toBeInTheDocument())
  })

  it('keeps the dialog open and shows the error when the action fails', async () => {
    const user = userEvent.setup()
    const onConfirm = vi.fn().mockRejectedValue(new ApiError('Reset refused', 409))
    renderPage(props({ danger: () => [reset(onConfirm)] }))
    await user.click(await screen.findByRole('button', { name: 'Reset…' }))
    const dialog = screen.getByRole('dialog', { name: 'Reset all settings?' })
    await user.click(within(dialog).getByRole('button', { name: 'Reset' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Reset refused')
    expect(dialog).toBeInTheDocument()
  })
})

describe('FormPage — secrets, selects, read-only rows and tests', () => {
  function credentials(
    onSubmit: FormSection['onSubmit'],
    overrides: Partial<FormSection> = {},
  ): FormSection {
    return {
      id: 'credentials',
      title: 'Credentials',
      badges: <span>Stored in vault</span>,
      intro: <p>Used by analysts in Claude Code.</p>,
      fields: [
        { kind: 'secret', name: 'clientId', label: 'Client ID', state: 'unset', input: 'text' },
        { kind: 'secret', name: 'clientSecret', label: 'Client Secret', state: 'set' },
        {
          kind: 'secret',
          name: 'pinnedKey',
          label: 'Pinned key',
          state: 'pinned',
          pinned: 'Set by AGNES_PINNED_KEY',
        },
        {
          kind: 'select',
          name: 'region',
          label: 'Region',
          options: [
            { value: 'eu', label: 'Europe' },
            { value: 'us', label: 'United States' },
          ],
        },
        { kind: 'readonly', name: 'project', label: 'Project', value: 'acme-prod' },
      ],
      values: { region: 'eu', clientSecret: 'must-not-be-shown' },
      onSubmit,
      ...overrides,
    }
  }

  it('renders badges, intro, read-only rows and never shows a stored secret', async () => {
    renderPage(props({ sections: () => [credentials(vi.fn())] }))
    const form = await screen.findByRole('form', { name: 'Credentials' })
    expect(screen.getByText('Stored in vault')).toBeInTheDocument()
    expect(screen.getByText('Used by analysts in Claude Code.')).toBeInTheDocument()
    expect(within(form).getByLabelText('Client ID')).toHaveValue('')
    const secret = within(form).getByLabelText('Client Secret')
    expect(secret).toHaveValue('')
    expect(secret).toHaveAttribute('type', 'password')
    expect(secret).toHaveAttribute('placeholder', 'Stored — enter a new value to replace it')
    expect(within(form).queryByRole('textbox', { name: 'Pinned key' })).toBeNull()
    expect(screen.getByRole('group', { name: 'Pinned key' })).toHaveTextContent(
      'Set by AGNES_PINNED_KEY',
    )
    expect(screen.getByRole('group', { name: 'Project' })).toHaveTextContent('acme-prod')
    expect(screen.queryByDisplayValue('must-not-be-shown')).toBeNull()
  })

  it('submits only the secrets that were typed and clears them after a save', async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn().mockResolvedValue(undefined)
    renderPage(props({ sections: () => [credentials(onSubmit)] }))
    const form = await screen.findByRole('form', { name: 'Credentials' })
    const secret = within(form).getByLabelText('Client Secret')
    await user.type(secret, 's3cret')
    await user.click(within(form).getByRole('button', { name: 'Save' }))
    await waitFor(() =>
      expect(onSubmit).toHaveBeenCalledWith({ clientSecret: 's3cret', region: 'eu' }),
    )
    await waitFor(() => expect(secret).toHaveValue(''))
    await user.click(screen.getByRole('button', { name: 'Go elsewhere' }))
    expect(await screen.findByText('Somewhere else')).toBeInTheDocument()
  })

  it('runs the section test against the typed values and shows the result', async () => {
    const user = userEvent.setup()
    const run = vi.fn().mockResolvedValue({ ok: true, message: 'Valid Client ID format' })
    renderPage(
      props({
        sections: () => [credentials(vi.fn(), { test: { label: 'Test', run } })],
      }),
    )
    const form = await screen.findByRole('form', { name: 'Credentials' })
    await user.type(within(form).getByLabelText('Client ID'), 'abc')
    await user.click(within(form).getByRole('button', { name: 'Test' }))
    expect(await within(form).findByRole('status')).toHaveTextContent('Valid Client ID format')
    expect(run).toHaveBeenCalledWith(expect.objectContaining({ clientId: 'abc' }))
  })

  it('reports a failed test as its message', async () => {
    const user = userEvent.setup()
    const run = vi.fn().mockRejectedValue(new ApiError('Connection refused', 502))
    renderPage(
      props({
        sections: () => [credentials(vi.fn(), { test: { label: 'Test connection', run } })],
      }),
    )
    const form = await screen.findByRole('form', { name: 'Credentials' })
    await user.click(within(form).getByRole('button', { name: 'Test connection' }))
    expect(await within(form).findByRole('status')).toHaveTextContent('Connection refused')
  })

  it('keeps a secret typed while its save is in flight, still marked unsaved', async () => {
    const user = userEvent.setup()
    let finish: () => void = () => {}
    const onSubmit = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          finish = resolve
        }),
    )
    renderPage(props({ sections: () => [credentials(onSubmit)] }))
    const form = await screen.findByRole('form', { name: 'Credentials' })
    const secret = within(form).getByLabelText('Client Secret')
    await user.type(secret, 'old-token')
    await user.click(within(form).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1))
    await user.clear(secret)
    await user.type(secret, 'replacement-token')
    finish()
    await waitFor(() => expect(within(form).getByRole('button', { name: 'Save' })).toBeEnabled())
    expect(secret).toHaveValue('replacement-token')
    await user.click(screen.getByRole('button', { name: 'Go elsewhere' }))
    expect(await screen.findByRole('dialog', { name: 'Leave with unsaved changes?' })).toBeVisible()
  })

  it('hides a test result once the tested values change or the section saves', async () => {
    const user = userEvent.setup()
    const run = vi.fn().mockResolvedValue({ ok: true, message: 'Valid Client ID format' })
    const onSubmit = vi.fn().mockResolvedValue(undefined)
    renderPage(props({ sections: () => [credentials(onSubmit, { test: { label: 'Test', run } })] }))
    const form = await screen.findByRole('form', { name: 'Credentials' })
    const clientId = within(form).getByLabelText('Client ID')
    await user.type(clientId, 'abc')
    await user.click(within(form).getByRole('button', { name: 'Test' }))
    expect(await within(form).findByRole('status')).toHaveTextContent('Valid Client ID format')
    await user.type(clientId, 'x')
    expect(within(form).queryByRole('status')).toBeNull()
    await user.click(within(form).getByRole('button', { name: 'Test' }))
    expect(await within(form).findByRole('status')).toBeInTheDocument()
    await user.click(within(form).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(within(form).queryByRole('status')).toBeNull())
  })

  it('disables Save when the section says it cannot be saved', async () => {
    renderPage(props({ sections: () => [credentials(vi.fn(), { submitDisabled: true })] }))
    const form = await screen.findByRole('form', { name: 'Credentials' })
    expect(within(form).getByRole('button', { name: 'Save' })).toBeDisabled()
  })

  it('discards the drafts of the sections a danger action resets', async () => {
    const user = userEvent.setup()
    const clear: DangerAction = {
      id: 'clear',
      title: 'Clear credentials',
      description: 'Removes them.',
      actionLabel: 'Clear',
      confirmTitle: 'Clear credentials?',
      confirmLabel: 'Clear now',
      resetSections: ['credentials'],
      onConfirm: vi.fn().mockResolvedValue(undefined),
    }
    renderPage(props({ sections: () => [credentials(vi.fn())], danger: () => [clear] }))
    const form = await screen.findByRole('form', { name: 'Credentials' })
    await user.type(within(form).getByLabelText('Client Secret'), 'draft')
    await user.click(screen.getByRole('button', { name: 'Clear' }))
    const dialog = screen.getByRole('dialog', { name: 'Clear credentials?' })
    await user.click(within(dialog).getByRole('button', { name: 'Clear now' }))
    await waitFor(() =>
      expect(
        within(screen.getByRole('form', { name: 'Credentials' })).getByLabelText('Client Secret'),
      ).toHaveValue(''),
    )
    await user.click(screen.getByRole('button', { name: 'Go elsewhere' }))
    expect(await screen.findByText('Somewhere else')).toBeInTheDocument()
  })
})

function sourceSection(onSubmit: FormSection['onSubmit']): FormSection {
  return {
    id: 'source',
    title: 'Source',
    fields: [
      {
        kind: 'text',
        name: 'slug',
        label: 'Slug',
        maxLength: 8,
        pattern: {
          regex: '^[a-z][a-z0-9-]*$',
          message: 'Use lowercase letters, digits and dashes.',
        },
        help: (values) => `Published as mcp-${String(values.slug ?? '')}`,
      },
      { kind: 'multiline', name: 'summary', label: 'Summary', maxLength: 20 },
      {
        kind: 'select',
        name: 'transport',
        label: 'Transport',
        options: [
          { value: 'stdio', label: 'stdio' },
          { value: 'http', label: 'HTTP' },
        ],
      },
      {
        kind: 'text',
        name: 'command',
        label: 'Command',
        maxLength: 4,
        visibleWhen: (values) => values.transport === 'stdio',
      },
      {
        kind: 'text',
        name: 'url',
        label: 'URL',
        visibleWhen: (values) => values.transport === 'http',
      },
      {
        kind: 'file',
        name: 'icon',
        label: 'Icon',
        accept: { 'image/png': ['.png'] },
        maxSize: 1024,
        current: 'old.png',
      },
    ],
    values: { slug: 'demo', summary: '', transport: 'stdio', command: 'npx', url: '' },
    onSubmit,
  }
}

function renderSource() {
  const onSubmit = vi.fn<FormSection['onSubmit']>().mockResolvedValue(undefined)
  renderPage(props({ sections: () => [sourceSection(onSubmit)] }))
  return onSubmit
}

describe('FormPage — text limits', () => {
  it('counts characters live against the maximum', async () => {
    const user = userEvent.setup()
    renderSource()
    const slug = await screen.findByLabelText(/Slug/)
    expect(screen.getByText('4 / 8')).toBeInTheDocument()
    expect(screen.getByText('0 / 20')).toBeInTheDocument()
    await user.type(slug, '-x')
    expect(screen.getByText('6 / 8')).toBeInTheDocument()
  })

  it('shows the length error after blur and blocks the save', async () => {
    const user = userEvent.setup()
    const onSubmit = renderSource()
    const slug = await screen.findByLabelText(/Slug/)
    await user.type(slug, '-too-long')
    await user.tab()
    expect(await screen.findByText('Use at most 8 characters.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('shows the pattern message for a value that does not match', async () => {
    const user = userEvent.setup()
    const onSubmit = renderSource()
    const slug = await screen.findByLabelText(/Slug/)
    await user.clear(slug)
    await user.type(slug, 'Bad')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Use lowercase letters, digits and dashes.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })
})

describe('FormPage — computed content and visibility', () => {
  it('recomputes help from the current values', async () => {
    const user = userEvent.setup()
    renderSource()
    const slug = await screen.findByLabelText(/Slug/)
    expect(screen.getByText('Published as mcp-demo')).toBeInTheDocument()
    await user.type(slug, 'x')
    expect(screen.getByText('Published as mcp-demox')).toBeInTheDocument()
  })

  it('shows fields for the chosen transport and submits only visible ones', async () => {
    const user = userEvent.setup()
    const onSubmit = renderSource()
    expect(await screen.findByLabelText(/Command/)).toBeInTheDocument()
    expect(screen.queryByLabelText(/URL/)).toBeNull()
    await user.click(screen.getByRole('combobox', { name: /Transport/ }))
    await user.click(await screen.findByRole('option', { name: 'HTTP' }))
    expect(screen.queryByLabelText(/Command/)).toBeNull()
    await user.type(screen.getByLabelText(/URL/), 'https://example.com')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() =>
      expect(onSubmit).toHaveBeenCalledWith({
        slug: 'demo',
        summary: '',
        transport: 'http',
        url: 'https://example.com',
      }),
    )
  })

  it('does not let an invalid hidden field block the save', async () => {
    const user = userEvent.setup()
    const onSubmit = renderSource()
    await user.type(await screen.findByLabelText(/Command/), '-y now')
    await user.tab()
    expect(await screen.findByText('Use at most 4 characters.')).toBeInTheDocument()
    await user.click(screen.getByRole('combobox', { name: /Transport/ }))
    await user.click(await screen.findByRole('option', { name: 'HTTP' }))
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1))
    expect(onSubmit.mock.calls[0]?.[0]).not.toHaveProperty('command')
  })
})

describe('FormPage — file field', () => {
  it('shows the current file and the accepted constraints', async () => {
    renderSource()
    expect(await screen.findByText('Current file: old.png')).toBeInTheDocument()
    expect(screen.getByText('PNG, up to 1 KB.')).toBeInTheDocument()
  })

  it('hands the chosen File to the save handler', async () => {
    const user = userEvent.setup()
    const onSubmit = renderSource()
    const icon = new File(['png'], 'icon.png', { type: 'image/png' })
    await user.upload(await screen.findByLabelText('Icon'), icon)
    expect(await screen.findByText('icon.png')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({ icon })))
  })

  it('rejects a file larger than the maximum and sends none', async () => {
    const user = userEvent.setup()
    const onSubmit = renderSource()
    const icon = new File(['png'], 'huge.png', { type: 'image/png' })
    Object.defineProperty(icon, 'size', { value: 4096 })
    await user.upload(await screen.findByLabelText('Icon'), icon)
    expect(await screen.findByText('huge.png is larger than 1 KB.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1))
    expect(onSubmit.mock.calls[0]?.[0]).not.toHaveProperty('icon')
  })

  it('drops the earlier choice when a replacement is rejected', async () => {
    const user = userEvent.setup()
    const onSubmit = renderSource()
    const input = await screen.findByLabelText('Icon')
    await user.upload(input, new File(['png'], 'icon.png', { type: 'image/png' }))
    expect(await screen.findByText('icon.png')).toBeInTheDocument()
    const huge = new File(['png'], 'huge.png', { type: 'image/png' })
    Object.defineProperty(huge, 'size', { value: 4096 })
    await user.upload(input, huge)
    expect(await screen.findByText('huge.png is larger than 1 KB.')).toBeInTheDocument()
    expect(screen.queryByText('icon.png')).toBeNull()
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1))
    expect(onSubmit.mock.calls[0]?.[0]).not.toHaveProperty('icon')
  })

  it('states a size limit rounded down, never above the real cap', async () => {
    const onSubmit = vi.fn<FormSection['onSubmit']>().mockResolvedValue(undefined)
    const section = sourceSection(onSubmit)
    renderPage(
      props({
        sections: () => [
          {
            ...section,
            fields: section.fields.map((field) =>
              field.kind === 'file' ? { ...field, maxSize: 1500 } : field,
            ),
          },
        ],
      }),
    )
    expect(await screen.findByText('PNG, up to 1.4 KB.')).toBeInTheDocument()
  })

  it('hides a test result once a different file is chosen', async () => {
    const user = userEvent.setup()
    const run = vi.fn().mockResolvedValue({ ok: true, message: 'Icon looks fine' })
    const onSubmit = vi.fn<FormSection['onSubmit']>().mockResolvedValue(undefined)
    renderPage(
      props({ sections: () => [{ ...sourceSection(onSubmit), test: { label: 'Test', run } }] }),
    )
    const input = await screen.findByLabelText('Icon')
    await user.upload(input, new File(['a'], 'first.png', { type: 'image/png' }))
    await user.click(screen.getByRole('button', { name: 'Test' }))
    expect(await screen.findByRole('status')).toHaveTextContent('Icon looks fine')
    await user.upload(input, new File(['bb'], 'second.png', { type: 'image/png' }))
    await waitFor(() => expect(screen.queryByText('Icon looks fine')).toBeNull())
  })
})

function DetailWithForm({
  onSubmit,
  record = 'acme',
}: {
  onSubmit: FormSection['onSubmit']
  record?: string
}) {
  const forms = useFormSections()
  const general = section(onSubmit)
  return (
    <DetailPage
      query={{ isPending: false, isError: false, data: SETTINGS }}
      header={() => ({ eyebrow: 'Settings', title: 'Acme' })}
      sections={() => [
        {
          id: general.id,
          title: general.title,
          meta: general.description,
          body: forms.body(general, record),
        },
        { id: 'about', title: 'About', body: <p>Read-only facts</p> },
      ]}
      loading={<p>Loading…</p>}
      notFound={<p>Not found</p>}
    >
      {forms.guard}
    </DetailPage>
  )
}

describe('useFormSections — a form inside another archetype', () => {
  it('renders the section form in a detail section body and saves it', async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn().mockResolvedValue(undefined)
    renderRoute(() => <DetailWithForm onSubmit={onSubmit} />)
    expect(await screen.findByText('Read-only facts')).toBeInTheDocument()
    await user.click(screen.getByRole('switch', { name: /Enabled/ }))
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(onSubmit).toHaveBeenCalledWith({ ...SETTINGS, enabled: true }))
    await user.click(screen.getByRole('button', { name: 'Go elsewhere' }))
    expect(await screen.findByText('Somewhere else')).toBeInTheDocument()
  })

  it('starts the form over when the detail page shows another record', async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn().mockResolvedValue(undefined)
    let setRecord: (record: string) => void = () => undefined
    function Switching() {
      const [record, set] = useState('acme')
      setRecord = set
      return <DetailWithForm onSubmit={onSubmit} record={record} />
    }
    renderRoute(() => <Switching />)
    const toggle = await screen.findByRole('switch', { name: /Enabled/ })
    await user.click(toggle)
    expect(toggle).toBeChecked()
    act(() => setRecord('globex'))
    expect(await screen.findByRole('switch', { name: /Enabled/ })).not.toBeChecked()
  })

  it('asks before leaving while the section form has unsaved changes', async () => {
    const user = userEvent.setup()
    renderRoute(() => <DetailWithForm onSubmit={vi.fn().mockResolvedValue(undefined)} />)
    await user.click(await screen.findByRole('switch', { name: /Enabled/ }))
    await user.click(screen.getByRole('button', { name: 'Go elsewhere' }))
    expect(await screen.findByRole('dialog', { name: 'Leave with unsaved changes?' })).toBeVisible()
  })
})

describe('FormPage — save button', () => {
  it('is enabled by default and stays disabled until edited when the section opts in', async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn().mockResolvedValue(undefined)
    renderPage(props({ sections: () => [{ ...section(onSubmit), disableSubmitUntilDirty: true }] }))
    expect(await screen.findByRole('button', { name: 'Save' })).toBeDisabled()
    await user.type(screen.getByLabelText(/Name/), '!')
    expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled()
  })

  it('submits from a pristine section by default', async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn().mockResolvedValue(undefined)
    renderPage(props({ sections: () => [section(onSubmit)] }))
    await user.click(await screen.findByRole('button', { name: 'Save' }))
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1))
  })
})

describe('FormPage — text suggestions', () => {
  it('loads suggestions from the current values into the field', async () => {
    const user = userEvent.setup()
    const load = vi.fn().mockResolvedValue([
      { value: 'orders', label: 'orders (TABLE)' },
      { value: 'orders_v', label: 'orders_v (VIEW)' },
    ])
    renderPage(
      props({
        sections: () => [
          {
            id: 'source',
            title: 'Source',
            fields: [
              { kind: 'text', name: 'dataset', label: 'Dataset' },
              {
                kind: 'text',
                name: 'table',
                label: 'Table',
                suggest: {
                  label: 'List tables',
                  busyLabel: 'Listing…',
                  load,
                  loaded: (count) => `Loaded ${count} tables`,
                  empty: () => 'No tables.',
                  dependsOn: ['dataset'],
                },
              },
            ],
            values: { dataset: 'sales', table: '' },
            onSubmit: vi.fn().mockResolvedValue(undefined),
          },
        ],
      }),
    )
    const table = await screen.findByLabelText('Table')
    const suggestions = () =>
      table instanceof HTMLInputElement
        ? Array.from(table.list?.options ?? []).map((option) => option.value)
        : []
    await user.click(screen.getByRole('button', { name: 'List tables' }))
    await waitFor(() => expect(load).toHaveBeenCalledWith({ dataset: 'sales', table: '' }))
    await waitFor(() => expect(suggestions()).toEqual(['orders', 'orders_v']))
    await user.type(screen.getByLabelText('Dataset'), 'x')
    expect(suggestions()).toEqual([])
  })
})
