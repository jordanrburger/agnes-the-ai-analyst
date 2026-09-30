import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  Outlet,
  RouterProvider,
} from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../api/errors'
import { FormPage, type DangerAction, type FormPageProps, type FormSection } from './FormPage'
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
    component: () => <FormPage {...pageProps} />,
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

  it('submits the edited values and treats them as the new baseline', async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn().mockResolvedValue(undefined)
    renderPage(props({ sections: () => [section(onSubmit)] }))
    await user.click(await screen.findByRole('switch', { name: /Enabled/ }))
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(onSubmit).toHaveBeenCalledWith({ ...SETTINGS, enabled: true }))
    await user.click(screen.getByRole('button', { name: 'Go elsewhere' }))
    expect(await screen.findByText('Somewhere else')).toBeInTheDocument()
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
    expect(await screen.findByRole('dialog', { name: 'Leave with unsaved changes?' })).toHaveClass(
      'is-open',
    )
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

describe('FormPage — leave guard', () => {
  it('asks before leaving with unsaved changes and stays on cancel', async () => {
    const user = userEvent.setup()
    renderPage(props())
    await user.click(await screen.findByRole('switch', { name: /Enabled/ }))
    await user.click(screen.getByRole('button', { name: 'Go elsewhere' }))
    const dialog = await screen.findByRole('dialog', { name: 'Leave with unsaved changes?' })
    expect(dialog).toHaveClass('is-open')
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(dialog).not.toHaveClass('is-open'))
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
    expect(dialog).toHaveClass('is-open')
    expect(onConfirm).not.toHaveBeenCalled()
    await user.click(within(dialog).getByRole('button', { name: 'Reset' }))
    expect(onConfirm).toHaveBeenCalledTimes(1)
    await waitFor(() => expect(dialog).not.toHaveClass('is-open'))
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
    expect(dialog).toHaveClass('is-open')
    finish()
    await waitFor(() => expect(dialog).not.toHaveClass('is-open'))
  })

  it('keeps the dialog open and shows the error when the action fails', async () => {
    const user = userEvent.setup()
    const onConfirm = vi.fn().mockRejectedValue(new ApiError('Reset refused', 409))
    renderPage(props({ danger: () => [reset(onConfirm)] }))
    await user.click(await screen.findByRole('button', { name: 'Reset…' }))
    const dialog = screen.getByRole('dialog', { name: 'Reset all settings?' })
    await user.click(within(dialog).getByRole('button', { name: 'Reset' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Reset refused')
    expect(dialog).toHaveClass('is-open')
  })
})
