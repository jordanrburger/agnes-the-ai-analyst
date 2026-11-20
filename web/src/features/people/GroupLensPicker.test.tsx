import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { sessionFetch } from '../../api/sessionExpiry'
import { GroupLensPicker } from './GroupLensPicker'

const row = (id: string, label: string) => ({
  id,
  label,
  name: label,
  origin: 'google',
  member_count: 3,
  unlisted: false,
})

vi.mock('../../api/sessionExpiry', () => ({
  sessionFetch: vi.fn(async (path: string) => {
    const body = path.startsWith('/api/directory/groups/g1')
      ? { ...row('g1', 'Finance'), members: { data: [], has_more: false, total: 0 } }
      : {
          data: [row('g1', 'Finance')],
          has_more: false,
          next_cursor: null,
          total: 1,
        }
    return new Response(JSON.stringify(body), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    })
  }),
}))

afterEach(() => vi.clearAllMocks())

function mount(value: string | undefined, onChange = vi.fn()) {
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <GroupLensPicker value={value} onChange={onChange} />
    </QueryClientProvider>,
  )
  return onChange
}

describe('the group lens picker', () => {
  it('picks a group from the searched list', async () => {
    const user = userEvent.setup()
    const onChange = mount(undefined)
    await user.click(screen.getByRole('button', { name: 'Choose a group…' }))
    await user.type(screen.getByRole('searchbox'), 'Fin')
    await user.click(await screen.findByRole('checkbox', { name: /Finance/ }))
    await user.click(screen.getByRole('button', { name: 'Show its members' }))
    expect(onChange).toHaveBeenCalledWith('g1')
    const asked = vi.mocked(sessionFetch).mock.calls.map((call) => String(call[0]))
    expect(asked.some((path) => path.includes('/api/directory/groups?q=Fin&limit=25'))).toBe(true)
  })

  it('names the picked group in a chip that clears it', async () => {
    const user = userEvent.setup()
    const onChange = mount('g1')
    expect(await screen.findByText('Group: Finance')).toBeTruthy()
    await user.click(screen.getByRole('button', { name: 'Clear the group' }))
    expect(onChange).toHaveBeenCalledWith(undefined)
  })
})
