import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import type { Column } from '../patterns'
import { queryColumns } from './certified-queries/columns'
import type { CertifiedQuery } from './certified-queries/types'
import { decisionColumns } from './decisions/columns'
import type { Decision } from './decisions/types'
import { issueColumns } from './issues/columns'
import type { IssueQueueRow } from './issues/types'
import { profileAside } from './me-profile/sections'
import type { Profile } from './me-profile/api'
import { metricColumns } from './metrics/columns'
import type { MetricRow } from './metrics/types'
import { overviewRows } from './semantic-model-overview/rows'
import type { SemanticModelOverview } from './semantic-model-overview/types'
import { noteColumns } from './user-memory/columns'
import type { MemoryRow } from './user-memory/api'

async function mount(node: ReactNode) {
  const history = createMemoryHistory({ initialEntries: ['/'] })
  const router = createRouter({
    routeTree: createRootRoute({ component: () => <>{node}</> }),
    history,
  })
  render(<RouterProvider router={router} />)
  await screen.findAllByRole('link')
  return history
}

function cell<T>(columns: Column<T>[], id: string, row: T): ReactNode {
  const column = columns.find((c) => c.id === id)
  if (!column) throw new Error(`no column ${id}`)
  return column.cell(row)
}

describe('in-app links stay in the tab', () => {
  it('opens a metric in its sheet, not a new tab', async () => {
    const onOpen = vi.fn()
    const row = { id: 'sales/revenue', name: 'revenue' } as MetricRow
    const history = await mount(cell(metricColumns(false, onOpen), 'metric', row))
    const link = screen.getByRole('link')
    expect(link).not.toHaveAttribute('target')
    await userEvent.click(link)
    expect(onOpen).toHaveBeenCalledWith(row)
    expect(history.location.pathname).toBe('/')
  })

  it('navigates a certified query metric link client-side', async () => {
    const row = { slug: 'q-1', title: 'Q one', metric_id: 'sales/revenue' } as CertifiedQuery
    const history = await mount(
      <>
        {cell(queryColumns(vi.fn()), 'title', row)}
        {cell(queryColumns(vi.fn()), 'metric', row)}
      </>,
    )
    for (const link of screen.getAllByRole('link')) expect(link).not.toHaveAttribute('target')
    const metric = screen.getByRole('link', { name: 'sales/revenue' })
    await userEvent.click(metric)
    expect(history.location.href).toBe(metric.getAttribute('href'))
  })

  it('keeps a decision and an issue link in the tab', async () => {
    const decision = { id: 'd-1', title: 'Use UTC' } as Decision
    const issue = { id: 'i-1', title: 'Broken chart' } as IssueQueueRow
    await mount(
      <>
        {cell(decisionColumns(vi.fn()), 'title', decision)}
        {cell(issueColumns(false, { basePath: '/admin/issues' }), 'title', issue)}
      </>,
    )
    for (const link of screen.getAllByRole('link')) expect(link).not.toHaveAttribute('target')
  })

  it('opens the source conversation of a memory in the same tab', async () => {
    const row = { id: 'm-1', source_session_id: 's 1', created_at: null } as MemoryRow
    const history = await mount(cell(noteColumns([row]), 'source', row))
    const link = screen.getByRole('link', { name: 'From a conversation' })
    expect(link).not.toHaveAttribute('target')
    await userEvent.click(link)
    expect(history.location.pathname).toBe('/chat')
    expect(history.location.search).toBe('?session=s%201')
  })

  it('keeps semantic model object and cross links in the tab', async () => {
    const overview = {
      slug: 'sales',
      active_tab: 'datasets',
      datasets: [{ name: 'orders', field_count: 3 }],
    } as unknown as SemanticModelOverview
    const [row] = overviewRows(overview, undefined)
    await mount(
      <>
        {row?.cells.name}
        {row?.cells.related}
      </>,
    )
    for (const link of screen.getAllByRole('link')) expect(link).not.toHaveAttribute('target')
  })

  it('opens the profile shortcuts in the same tab', async () => {
    const profile = {
      account: { email: 'a@b.c', name: 'A', created_at: '2026-01-01T00:00:00Z' },
      memberships: [],
    } as unknown as Profile
    const elsewhere = profileAside(profile, { data: undefined } as never).find(
      (section) => section.id === 'elsewhere',
    )
    const history = await mount(elsewhere?.body)
    for (const link of screen.getAllByRole('link')) expect(link).not.toHaveAttribute('target')
    await userEvent.click(screen.getByRole('link', { name: 'Your stack' }))
    expect(history.location.href).toBe('/library?stack=in_stack')
  })
})
