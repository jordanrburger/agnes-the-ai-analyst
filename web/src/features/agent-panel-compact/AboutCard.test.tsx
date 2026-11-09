import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen } from '@testing-library/react'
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
    expect(await screen.findByDisplayValue('Before the chat')).toBeTruthy()

    onServer = settings('Changed in the chat')
    await act(() => refreshAbout(client, AGENT.id))

    expect(await screen.findByDisplayValue('Changed in the chat')).toBeTruthy()
  })
})
