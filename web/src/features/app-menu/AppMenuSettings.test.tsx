import { TooltipProvider } from '@keboola/design'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { ApiClient } from '../../api/client'
import { useFormSections } from '../../patterns/FormPage'
import { AppMenuSettings } from './AppMenuSettings'

const TABS = [
  { id: 'income-statement', label: 'Income statement', path: '/app/financials?lens=income' },
  { id: 'cash-flow', label: 'Cash flow', path: '/app/cash' },
]

function fakeApi(saved: boolean) {
  const section = {
    app_slug: 'finance',
    app_name: 'Finance app',
    label: 'Financial',
    items: TABS.map((tab) => ({
      tab_id: tab.id,
      label: tab.label,
      path: tab.path,
      href: `/apps/view/finance?tab=${tab.id}`,
    })),
  }
  const ok = (data: unknown) => Promise.resolve({ data, response: { ok: true, status: 200 } })
  const GET = vi.fn((path: string) =>
    path === '/api/app-menu'
      ? ok({ sections: saved ? [section] : [] })
      : ok({ status: 'ready', enabled: true, tabs: TABS }),
  )
  const DELETE = vi.fn(() =>
    Promise.resolve({ data: undefined, response: { ok: true, status: 204 } }),
  )
  const PUT = vi.fn(() => ok(section))
  return { api: { GET, PUT, DELETE } as unknown as ApiClient, DELETE, PUT }
}

function Harness({ api }: { api: ApiClient }) {
  const form = useFormSections()
  return (
    <AppMenuSettings
      api={api}
      slug="finance"
      appName="Finance app"
      visibility="private"
      form={form}
    />
  )
}

function renderSettings(api: ApiClient) {
  const root = createRootRoute({
    component: () => (
      <QueryClientProvider client={new QueryClient()}>
        <TooltipProvider>
          <Harness api={api} />
        </TooltipProvider>
      </QueryClientProvider>
    ),
  })
  const router = createRouter({ routeTree: root, history: createMemoryHistory() })
  render(<RouterProvider router={router} />)
}

describe('AppMenuSettings', () => {
  it('shows the saved section without offering to save it again', async () => {
    renderSettings(fakeApi(true).api)
    expect(await screen.findByDisplayValue('Financial')).toBeInTheDocument()
    expect(screen.getByRole('list', { name: 'Pages in the menu' })).toHaveTextContent(
      /Income statement.*Cash flow/,
    )
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
    expect(screen.getByText(/This app is private, so the section shows only/)).toBeInTheDocument()
  })

  it('asks before taking the section out of everyone’s menu', async () => {
    const user = userEvent.setup()
    const fake = fakeApi(true)
    renderSettings(fake.api)
    await user.click(await screen.findByRole('switch', { name: 'Show in the left menu' }))
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Remove “Financial” from the left menu?')).toBeInTheDocument()
    expect(fake.DELETE).not.toHaveBeenCalled()
  })

  it('shows a missing section name at the name field', async () => {
    const user = userEvent.setup()
    const fake = fakeApi(true)
    renderSettings(fake.api)
    const name = await screen.findByDisplayValue('Financial')
    await user.clear(name)
    await user.type(name, '   ')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await screen.findByText('Name the section.')
    expect(name).toHaveAccessibleDescription(expect.stringContaining('Name the section.'))
    expect(name).toHaveAttribute('aria-invalid', 'true')
    expect(screen.queryByText('Check the highlighted fields.')).toBeNull()
  })
})
