import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { ApiClient } from '../../api/client'
import type { AdoptionHome } from './api'
import { HOME_KINDS } from '../dashboard/homeEvents'
import { HomeUsage, KIND_WORDS, homeItemLabel, homeTiles } from './HomeUsage'

function renderWith(
  data: AdoptionHome,
  search = { term: '', setTerm: (_: string) => undefined as void, committed: '' },
) {
  const api = { GET: async () => ({ data, response: new Response(null, { status: 200 }) }) }
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <HomeUsage api={api as unknown as ApiClient} window="7d" search={search} />
    </QueryClientProvider>,
  )
}

const home: AdoptionHome = {
  window: '7d',
  available: true,
  recording: true,
  people: 4,
  visits: 9,
  acted_people: 3,
  opens: 5,
  pins_added: 2,
  pins_removed: 1,
  kinds: [
    { item: 'needs_you', kind: 'review', opens: 3, people: 2 },
    { item: 'number', kind: 'artifact', opens: 2, people: 2 },
  ],
  persons: [
    {
      user_id: 'u1',
      name: 'Ana Controller',
      email: 'ana@example.com',
      days: 3,
      visits: 5,
      opens: 4,
      last_seen: '2026-12-03T08:10:00+00:00',
    },
    { user_id: null, name: null, email: null, days: 1, visits: 1, opens: 0, last_seen: null },
  ],
  persons_truncated: false,
}

describe('Home usage on the adoption page', () => {
  it('says how many opened Home, how many acted and what they opened', () => {
    expect(homeTiles(home).map(({ label, value, footnote }) => [label, value, footnote])).toEqual([
      ['Opened Home', '4', '9 visits'],
      ['Opened something from it', '3', '75% of those who opened Home'],
      ['Items opened from Home', '5', '2 numbers · 3 waiting items'],
      ['Numbers pinned', '2', '1 unpinned'],
    ])
  })

  it('has no share to give when nobody opened Home', () => {
    const tiles = homeTiles({ ...home, people: 0, acted_people: 0 })
    expect(tiles[1]?.footnote).toBe('a number or a waiting item')
  })

  it('names what was opened in words, and an unknown kind as other', () => {
    expect(homeItemLabel({ item: 'needs_you', kind: 'access' })).toBe(
      'Waiting on you: access request',
    )
    expect(homeItemLabel({ item: 'number', kind: 'metric' })).toBe('Number from a metric')
    expect(homeItemLabel({ item: 'number', kind: 'artifact' })).toBe('Number from an artifact')
    expect(homeItemLabel({ item: 'number', kind: null })).toBe('Number')
    expect(homeItemLabel({ item: 'needs_you', kind: 'mystery' })).toBe('Waiting on you: other')
  })

  it('has words for every kind Home can record', () => {
    for (const kind of HOME_KINDS.filter((k) => k !== 'other'))
      expect(KIND_WORDS[kind as keyof typeof KIND_WORDS], kind).toBeTruthy()
  })

  const empty = {
    ...home,
    persons: [],
    people: 0,
    visits: 0,
    acted_people: 0,
    opens: 0,
    pins_added: 0,
    pins_removed: 0,
    kinds: [],
  }

  it('points to the switch when product events are off and nothing was counted', async () => {
    renderWith({ ...empty, recording: false })
    expect(
      await screen.findByText('Home usage is counted only while product events are on.'),
    ).toBeTruthy()
    expect(screen.getByRole('link', { name: /Turn on product events/ }).getAttribute('href')).toBe(
      '/admin/server-config',
    )
  })

  it('says nobody opened Home when counting is on and the window is empty', async () => {
    renderWith(empty)
    expect(await screen.findByText('Nobody opened Home in this window.')).toBeTruthy()
  })

  it('keeps earlier counts visible with a note once product events are off', async () => {
    renderWith({ ...home, recording: false })
    expect(await screen.findByText(/new visits aren’t counted/)).toBeTruthy()
    expect(screen.getByText('Waiting on you: review')).toBeTruthy()
  })

  it('lists who opened Home and on how many days', async () => {
    renderWith(home)
    const person = await screen.findByRole('link', { name: /Ana Controller/ })
    expect(person.getAttribute('href')).toBe('/admin/adoption/users/u1')
    expect(screen.getByText('Deleted user')).toBeTruthy()
    expect(screen.getByRole('columnheader', { name: 'Days on Home' })).toBeTruthy()
  })

  it('keeps the search box and a way back when a search finds nobody', async () => {
    const setTerm = vi.fn()
    renderWith({ ...home, persons: [] }, { term: 'zed', setTerm, committed: 'zed' })
    expect(await screen.findByRole('searchbox')).toBeTruthy()
    const clears = screen.getAllByRole('button', { name: /clear/i })
    expect(clears.length).toBeGreaterThan(0)
    for (const clear of clears) {
      setTerm.mockClear()
      fireEvent.click(clear)
      expect(setTerm).toHaveBeenCalledWith('')
    }
  })

  it('says Postgres is needed instead of pointing to a switch that cannot help', async () => {
    renderWith({ ...home, available: false, recording: false })
    expect(
      await screen.findByText('Home usage needs an instance that runs on Postgres.'),
    ).toBeTruthy()
    expect(screen.queryByRole('link', { name: /Turn on product events/ })).toBeNull()
  })
})
