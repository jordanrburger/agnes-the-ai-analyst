import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { ASK_HANDOFF_KEY } from '../../patterns/askHandoff'
import { homeDashboardApi } from './api'
import { Composer } from './HomeAsk'

const json = (body: unknown) =>
  new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } })

afterEach(() => {
  vi.unstubAllGlobals()
  sessionStorage.clear()
})

describe('Home loading', () => {
  it('carries the rail list answered flag through', async () => {
    const sessions = [
      {
        id: 'waiting',
        title: 'Which accounts churned last quarter',
        message_count: 1,
        answered: false,
      },
      {
        id: 'done',
        title: 'Price check on Northwind partner discounts',
        message_count: 2,
        answered: true,
      },
    ]
    vi.stubGlobal('fetch', async () => json({ sessions }))
    const client = homeDashboardApi(createApiClient('csrf', 'http://localhost'))
    const chats = await client.recentChats()
    expect(chats.map((chat) => [chat.id, chat.answered])).toEqual([
      ['waiting', false],
      ['done', true],
    ])
  })

  it('can send a suggested question while a live number and the day are still pending', async () => {
    const question = 'Which orders should I look at today?'
    const paths: string[] = []
    let finishNumber: (response: Response) => void = () => undefined
    const pendingNumber = new Promise<Response>((resolve) => {
      finishNumber = resolve
    })
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(new Request(input, init).url).pathname
      paths.push(path)
      if (path === '/api/me/home/metrics/slow') return pendingNumber
      if (path === '/api/me/home/pins')
        return json({
          pins: [
            {
              id: 'p1',
              artifact_id: '',
              kind: 'metric',
              query_name: 'slow',
              available: true,
              position: 0,
            },
          ],
          limit: 8,
        })
      if (path === '/api/chat/sessions')
        return json({
          sessions: ['a', 'b', 'c'].map((id) => ({
            id,
            title: id,
            message_count: 4,
            answered: true,
          })),
        })
      if (path === '/api/chat/suggestions')
        return json({
          items: [question, 'Summarize sales', 'Find an owner'].map((label) => ({
            id: label,
            label,
            description: 'Suggested',
          })),
        })
      throw new Error(`Unexpected request: ${path}`)
    })
    const client = homeDashboardApi(createApiClient('csrf', 'http://localhost'))
    const queries = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const user = userEvent.setup()
    try {
      render(
        <QueryClientProvider client={queries}>
          <Composer
            brand="Agnes"
            client={client}
            summary={{ agents: undefined, schedules: undefined, connections: undefined }}
            day={{ meetings: [], tasks: [], agents: undefined, needs: [], pending: true }}
          />
        </QueryClientProvider>,
      )
      await waitFor(() => expect(paths).toContain('/api/me/home/metrics/slow'))
      await user.click(
        await screen.findByRole('button', { name: new RegExp(question.replace('?', '\\?')) }),
      )
      await waitFor(() =>
        expect(JSON.parse(sessionStorage.getItem(ASK_HANDOFF_KEY) ?? '{}').text).toBe(question),
      )
      expect(queries.getQueryState(['home-dashboard', 'metric', 'slow'])?.fetchStatus).toBe(
        'fetching',
      )
    } finally {
      finishNumber(
        json({
          columns: ['value'],
          rows: [[1]],
          row_count: 1,
          truncated: false,
          refreshed_at: new Date().toISOString(),
        }),
      )
      queries.clear()
    }
  })
})
