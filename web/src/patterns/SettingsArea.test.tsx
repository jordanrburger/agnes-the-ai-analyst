import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  Outlet,
  RouterProvider,
} from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import {
  WORKSPACE_ITEMS,
  workspaceIndex,
  workspaceNav,
  type WorkspaceSettings,
} from './fixtures/settings'
import { SettingsArea, type SettingsAreaProps } from './SettingsArea'
import { SettingsConfirmationRequired } from './settingsParts'

const DATA: WorkspaceSettings = { items: WORKSPACE_ITEMS }

function props(area: string, overrides: Partial<SettingsAreaProps<WorkspaceSettings>> = {}) {
  return {
    query: { isPending: false, isError: false, data: DATA },
    header: () => ({ title: area === 'access' ? 'Sign-in & access' : 'Look & feel' }),
    nav: () => workspaceNav(area),
    settings: (d: WorkspaceSettings) => d.items.filter((i) => i.area === area),
    search: { index: workspaceIndex },
    onSave: vi.fn().mockResolvedValue('Saved.'),
    loading: <p>Loading…</p>,
    failed: <p>Failed</p>,
    ...overrides,
  } satisfies SettingsAreaProps<WorkspaceSettings>
}

function renderArea(pageProps: SettingsAreaProps<WorkspaceSettings>, at = '/') {
  const history = createMemoryHistory({ initialEntries: [at] })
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
  const page = createRoute({
    getParentRoute: () => rootRoute,
    path: '/',
    component: () => <SettingsArea {...pageProps} />,
  })
  const elsewhere = createRoute({
    getParentRoute: () => rootRoute,
    path: '/elsewhere',
    component: () => <p>Somewhere else</p>,
  })
  const router = createRouter({ routeTree: rootRoute.addChildren([page, elsewhere]), history })
  render(<RouterProvider router={router} />)
  return router
}

describe('SettingsArea', () => {
  it('shows essentials on top and folds the rest into advanced groups', async () => {
    renderArea(props('look'))
    const essentials = await screen.findByRole('heading', { name: 'Essentials' })
    expect(essentials).toBeInTheDocument()
    expect(screen.getByLabelText('Instance name')).toHaveValue('Acme Analytics')
    expect(screen.getByRole('radio', { name: 'Sidebar' })).toBeInTheDocument()
    expect(screen.queryByLabelText('Keep activity for')).toBeNull()
    await userEvent.click(screen.getByText('Pages'))
    const keep = await screen.findByRole('radiogroup', { name: 'Keep activity for' })
    expect(within(keep).getByRole('radio', { name: 'Forever' })).toBeChecked()
    await userEvent.click(within(keep).getByRole('radio', { name: '90 days' }))
    expect(within(keep).getByRole('radio', { name: '90 days' })).toBeChecked()
    await userEvent.click(within(keep).getByRole('radio', { name: 'Other…' }))
    await userEvent.clear(screen.getByRole('textbox', { name: 'Keep activity for' }))
    await userEvent.type(screen.getByRole('textbox', { name: 'Keep activity for' }), '45')
    expect(screen.getByRole('region', { name: 'Unsaved changes' })).toBeInTheDocument()
  })

  it('marks the area current in the sidebar', async () => {
    renderArea(props('look'))
    const nav = await screen.findByRole('navigation', { name: 'Instance settings areas' })
    expect(within(nav).getByRole('link', { name: /Look & feel/ })).toHaveAttribute(
      'aria-current',
      'page',
    )
    expect(within(nav).getByRole('link', { name: /Sign-in & access/ })).toHaveTextContent(
      '1 thing needs attention',
    )
    expect(within(nav).getByRole('link', { name: /Look & feel/ })).not.toHaveTextContent(
      'attention',
    )
  })

  it('links its change history to the history page, filtered to this area', async () => {
    renderArea(props('look', { historyHref: '/settings/history?area=look' }))
    await screen.findByText('Look & feel', { selector: 'h1' })
    const link = document.querySelector('a[href="/settings/history?area=look"]')
    expect(link).toHaveTextContent('Change history')
  })

  it('reviews and saves only this area', async () => {
    const onSave = vi.fn().mockResolvedValue('Saved 1 change.')
    renderArea(props('look', { onSave }))
    const name = await screen.findByLabelText('Instance name')
    await userEvent.clear(name)
    await userEvent.type(name, 'Acme Data')
    expect(screen.getByRole('region', { name: 'Unsaved changes' })).toHaveTextContent(
      '1 unsaved change in Look & feel',
    )
    await userEvent.click(screen.getByRole('button', { name: 'Review and save' }))
    const dialog = await screen.findByRole('dialog', { name: 'Review 1 change' })
    expect(dialog).toHaveTextContent('Acme Analytics → Acme Data')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save 1 change' }))
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1))
    const [changes] = onSave.mock.calls[0] as [{ item: { key: string }; after: unknown }[]]
    expect(changes.map((c) => [c.item.key, c.after])).toEqual([['look.name', 'Acme Data']])
    expect(await screen.findByText('Saved 1 change.')).toBeInTheDocument()
  })

  it('keeps an invalid structured edit out of review until it is corrected or discarded', async () => {
    const onSave = vi.fn().mockResolvedValue('Saved.')
    const items = WORKSPACE_ITEMS.map((item) =>
      item.key === 'look.name' ? { ...item, kind: 'map' as const, value: { original: 'a' } } : item,
    )
    renderArea(
      props('look', { onSave, query: { isPending: false, isError: false, data: { items } } }),
    )
    const field = await screen.findByLabelText('Instance name')
    const change = (value: string) => fireEvent.change(field, { target: { value } })
    const review = () => userEvent.click(screen.getByRole('button', { name: 'Review and save' }))

    change('{"partial":"b"}')
    change('{"partial":"b",')
    await review()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(onSave).not.toHaveBeenCalled()
    expect(field).toHaveValue('{"partial":"b",')

    await userEvent.click(field)
    change('{"partial":"c"}')
    change('{"partial":"c",')
    fireEvent.click(screen.getByRole('button', { name: 'Discard' }))
    expect(JSON.parse((field as HTMLTextAreaElement).value)).toEqual({ original: 'a' })
    expect(screen.queryByRole('region', { name: 'Unsaved changes' })).not.toBeInTheDocument()

    change('[]')
    await review()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()

    const corrected = { original: 'a', complete: 'b' }
    change(JSON.stringify(corrected))
    await review()
    const dialog = await screen.findByRole('dialog', { name: 'Review 1 change' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save 1 change' }))
    await waitFor(() =>
      expect(onSave).toHaveBeenCalledWith([expect.objectContaining({ after: corrected })], []),
    )
  })

  it('reviews a repair that saves the displayed choices without editing them', async () => {
    const items = WORKSPACE_ITEMS.map((item) =>
      item.key === 'access.methods' ? { ...item, repairLabel: 'Keep these sign-in methods' } : item,
    )
    const onSave = vi.fn().mockResolvedValue('Saved 1 change.')
    renderArea(
      props('access', { onSave, query: { isPending: false, isError: false, data: { items } } }),
    )
    const choice = await screen.findByRole('checkbox', { name: 'Google' })
    expect(choice).toBeChecked()
    await userEvent.click(screen.getByRole('button', { name: 'Keep these sign-in methods' }))
    expect(choice).toBeChecked()
    expect(onSave).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Review and save' }))
    const review = within(await screen.findByRole('dialog', { name: 'Review 1 change' }))
    const before = review.getByRole('deletion')
    const after = review.getByRole('insertion')
    expect(before.textContent?.trim()).toBeTruthy()
    expect(before.textContent?.trim()).not.toBe(after.textContent?.trim())
    expect(after).toHaveTextContent('Google')
    await userEvent.click(review.getByRole('button', { name: 'Save 1 change' }))
    expect(onSave).toHaveBeenCalledWith(
      [
        expect.objectContaining({
          item: expect.objectContaining({ key: 'access.methods' }),
          before: ['google'],
          after: ['google'],
          reset: false,
        }),
      ],
      [],
    )
  })

  it('needs an acknowledgement for a risky change and retries with a server confirmation', async () => {
    const onSave = vi
      .fn()
      .mockRejectedValueOnce(
        new SettingsConfirmationRequired(
          'confirm_widen',
          'Open sign-in?',
          'More people can sign in.',
        ),
      )
      .mockResolvedValueOnce('Saved.')
    renderArea(props('access', { onSave }))
    const chips = await screen.findByLabelText('Who can sign in')
    await userEvent.type(chips, 'acme.com{Enter}')
    await userEvent.click(screen.getByRole('button', { name: 'Review and save' }))
    const dialog = await screen.findByRole('dialog', { name: 'Review 1 change' })
    const save = within(dialog).getByRole('button', { name: 'Save 1 change' })
    expect(save).toBeDisabled()
    await userEvent.click(within(dialog).getByRole('checkbox'))
    await userEvent.click(save)
    const confirm = await screen.findByRole('dialog', { name: 'Open sign-in?' })
    await userEvent.click(within(confirm).getByRole('button', { name: 'Confirm and save' }))
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(2))
    expect(onSave.mock.calls[1]?.[1]).toEqual(['confirm_widen'])
  })

  it('rejects a chip that is not a domain', async () => {
    renderArea(props('access'))
    const chips = await screen.findByLabelText('Who can sign in')
    await userEvent.type(chips, 'not a domain{Enter}')
    expect(await screen.findByRole('alert')).toHaveTextContent('e.g. acme.com')
  })

  it('asks before leaving with unsaved changes', async () => {
    renderArea(props('look'))
    const name = await screen.findByLabelText('Instance name')
    await userEvent.type(name, '!')
    await userEvent.click(screen.getByRole('button', { name: 'Go elsewhere' }))
    const ask = await screen.findByRole('dialog', { name: 'Leave without saving?' })
    expect(ask).toHaveTextContent('1 unsaved change in Look & feel')
    await userEvent.click(within(ask).getByRole('button', { name: 'Leave' }))
    expect(await screen.findByText('Somewhere else')).toBeInTheDocument()
  })

  it('folds a setting the current choices make irrelevant, and unfolds it when they change', async () => {
    const items = WORKSPACE_ITEMS.map((i) =>
      i.key === 'look.retention'
        ? { ...i, onlyWhen: { key: 'look.nav', values: ['top'], text: 'Menu style is Top bar' } }
        : i,
    )
    renderArea(props('look', { query: { isPending: false, isError: false, data: { items } } }))
    await userEvent.click(await screen.findByText('Pages'))
    expect(
      screen.getByText(/1 setting only applies when Menu style is Top bar/),
    ).toBeInTheDocument()
    expect(screen.queryByRole('radiogroup', { name: 'Keep activity for' })).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Show them' }))
    expect(screen.getByRole('radiogroup', { name: 'Keep activity for' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Hide them' }))
    await userEvent.click(screen.getByRole('radio', { name: 'Top bar' }))
    expect(screen.getByRole('radiogroup', { name: 'Keep activity for' })).toBeInTheDocument()
    expect(screen.queryByText(/only applies when/)).toBeNull()
  })

  it('hides an essential its switch makes irrelevant until the switch changes', async () => {
    const items = WORKSPACE_ITEMS.map((i) =>
      i.key === 'look.spend'
        ? { ...i, onlyWhen: { key: 'look.nav', values: ['top'], text: 'Menu style is Top bar' } }
        : i,
    )
    renderArea(props('look', { query: { isPending: false, isError: false, data: { items } } }))
    await screen.findByText('Menu style')
    expect(screen.queryByText('Daily spend per person')).toBeNull()
    await userEvent.click(screen.getByRole('radio', { name: 'Top bar' }))
    expect(screen.getByText('Daily spend per person')).toBeInTheDocument()
  })

  it('says a shared lock once per group and states a locked switch instead of greying it', async () => {
    const reason = 'Set in the server configuration.'
    const locked = (key: string, label: string, value: boolean) => ({
      ...WORKSPACE_ITEMS.find((i) => i.key === 'access.legacy_mode')!,
      key,
      label,
      area: 'look',
      group: 'Pages',
      value,
      lockedReason: reason,
    })
    const items = [
      ...WORKSPACE_ITEMS,
      locked('look.a', 'Feature A', true),
      locked('look.b', 'Feature B', false),
    ]
    renderArea(props('look', { query: { isPending: false, isError: false, data: { items } } }))
    await userEvent.click(await screen.findByText('Pages'))
    const note = screen.getByText(/Settings marked “Set by the server”/).closest('p')
    expect(note).toHaveTextContent(reason)
    expect(screen.getAllByText(new RegExp(reason))).toHaveLength(1)
    expect(screen.queryByRole('switch', { name: 'Feature A' })).toBeNull()
    expect(screen.getByText('On')).toBeInTheDocument()
  })

  it('shows a folded setting that a link points at', async () => {
    const items = WORKSPACE_ITEMS.map((i) =>
      i.key === 'look.retention'
        ? { ...i, onlyWhen: { key: 'look.nav', values: ['top'], text: 'Menu style is Top bar' } }
        : i,
    )
    renderArea(
      props('look', { query: { isPending: false, isError: false, data: { items } } }),
      '/#setting-look-retention',
    )
    expect(await screen.findByRole('radiogroup', { name: 'Keep activity for' })).toBeInTheDocument()
  })

  it('opens the group holding a linked setting', async () => {
    renderArea(props('look'), '/#setting-look-retention')
    expect(await screen.findByLabelText('Keep activity for')).toBeInTheDocument()
  })

  it('disables every control of a read-only area and blames the server only for its own locks', async () => {
    renderArea(props('look', { readOnly: 'Only a super admin changes these.' }))
    expect(await screen.findByText('Only a super admin changes these.')).toBeInTheDocument()
    expect(screen.getByLabelText('Instance name')).toBeDisabled()
    await userEvent.click(screen.getByText('Limits'))
    expect(screen.getByLabelText('Query scan cap')).toBeDisabled()
    expect(screen.getAllByText('Set by the server')).toHaveLength(1)
    expect(screen.queryByRole('region', { name: 'Unsaved changes' })).toBeNull()
  })

  it('shows a locked setting read-only with the reason', async () => {
    renderArea(props('look'))
    await userEvent.click(await screen.findByText('Limits'))
    expect(screen.getByLabelText('Query scan cap')).toBeDisabled()
    expect(screen.getByText(/Set by the server operator/)).toBeInTheDocument()
  })

  it('searches across areas and links to the setting', async () => {
    renderArea(props('look'))
    await userEvent.type(await screen.findByLabelText('Search settings'), 'sign in')
    const link = await screen.findByRole('link', { name: /Who can sign in/ })
    expect(link).toHaveAttribute('href', '/settings/access#setting-access-domains')
  })

  it('renders the loading and failed nodes', () => {
    const { unmount } = render(
      <SettingsArea {...props('look')} query={{ isPending: true, isError: false }} />,
    )
    expect(screen.getByText('Loading…')).toBeInTheDocument()
    unmount()
    render(<SettingsArea {...props('look')} query={{ isPending: false, isError: true }} />)
    expect(screen.getByText('Failed')).toBeInTheDocument()
  })
})
