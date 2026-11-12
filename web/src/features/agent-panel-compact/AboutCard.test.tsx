import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { AgentIndexRow } from '../agents-list/model'
import { AboutCard } from './AboutCard'
import type { AgentSettings, CompactPanelApi } from './api'
import { refreshAbout } from './useSettingsSave'

const AGENT = {
  id: 'a1',
  name: 'Scout',
  slug: 'scout',
  status: 'ready',
  mine: true,
  editable: true,
  is_default: false,
  ownership: { kind: 'mine', owner_name: null, owner_active: true, via_groups: [] },
  sharing: null,
} as unknown as AgentIndexRow

const settings = (instructions: string): AgentSettings => ({
  name: 'Scout',
  role: 'Finds leads',
  instructions,
  boundPath: null,
  asksBefore: null,
})

describe('AboutCard', () => {
  it('shows a change made from the chat in the open card without reopening it', async () => {
    let onServer = settings('Before the chat')
    const api = { settings: () => Promise.resolve(onServer) } as unknown as CompactPanelApi
    const client = new QueryClient()
    render(
      <QueryClientProvider client={client}>
        <AboutCard agent={AGENT} api={api} />
      </QueryClientProvider>,
    )
    expect(await screen.findByText('Before the chat')).toBeTruthy()

    onServer = settings('Changed in the chat')
    await act(() => refreshAbout(client, AGENT.id))

    expect(await screen.findByText('Changed in the chat')).toBeTruthy()
  })

  it('opens the instructions for editing from their Edit button', async () => {
    const api = {
      settings: () => Promise.resolve(settings('Look for new leads daily')),
    } as unknown as CompactPanelApi
    render(
      <QueryClientProvider client={new QueryClient()}>
        <AboutCard agent={AGENT} api={api} />
      </QueryClientProvider>,
    )
    await screen.findByText('Look for new leads daily')
    fireEvent.click(screen.getByRole('button', { name: 'Edit Instructions' }))

    expect(await screen.findByDisplayValue('Look for new leads daily')).toBeTruthy()
  })

  it('keeps the saved instructions when editing is cancelled with Escape', async () => {
    const saved: string[] = []
    const api = {
      settings: () => Promise.resolve(settings('Look for new leads daily')),
      saveSetting: (_id: string, _field: string, next: AgentSettings) => {
        saved.push(next.instructions)
        return Promise.resolve(next)
      },
    } as unknown as CompactPanelApi
    render(
      <QueryClientProvider client={new QueryClient()}>
        <AboutCard agent={AGENT} api={api} />
      </QueryClientProvider>,
    )
    await screen.findByText('Look for new leads daily')
    fireEvent.click(screen.getByRole('button', { name: 'Edit Instructions' }))
    const field = await screen.findByDisplayValue('Look for new leads daily')
    fireEvent.change(field, { target: { value: 'Something else' } })
    fireEvent.keyDown(field, { key: 'Escape' })
    fireEvent.blur(field)

    expect(await screen.findByText('Look for new leads daily')).toBeTruthy()
    expect(saved).toEqual([])
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Edit Instructions' }))
  })
})
