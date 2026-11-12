import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it } from 'vitest'
import type { MemoryRow } from './user-memory/api'
import { noteColumns } from './user-memory/columns'

it('opens the source conversation of a memory in the same tab', async () => {
  const row = { id: 'm-1', source_session_id: 's 1', created_at: null } as MemoryRow
  const source = noteColumns([row]).find((c) => c.id === 'source')
  const history = createMemoryHistory({ initialEntries: ['/'] })
  const router = createRouter({
    routeTree: createRootRoute({ component: () => <>{source?.cell(row, new Set(['source']))}</> }),
    history,
  })
  render(<RouterProvider router={router} />)
  await userEvent.click(await screen.findByRole('link', { name: 'From a conversation' }))
  expect(history.location.href).toBe('/chat?session=s%201')
})
