import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { PersonPicker, invitableEmail, type PersonOption } from './PersonPicker'

const ADA: PersonOption = { id: 'u1', email: 'ada@example.com', name: 'Ada Lovelace' }
const GRACE: PersonOption = { id: 'u2', email: 'grace@example.com', name: 'Grace Hopper' }

function picker(props: Partial<Parameters<typeof PersonPicker>[0]> = {}) {
  const onChange = vi.fn()
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <PersonPicker
        id="member"
        aria-label="Add a member"
        source="test-people"
        search={async (term) => [ADA, GRACE].filter((p) => p.name?.toLowerCase().includes(term))}
        onChange={onChange}
        {...props}
      />
    </QueryClientProvider>,
  )
  return { onChange, box: screen.getByRole('combobox', { name: 'Add a member' }) }
}

describe('PersonPicker', () => {
  it('searches people and hands back the one picked', async () => {
    const user = userEvent.setup()
    const { onChange, box } = picker()
    await user.type(box, 'ada')
    await user.click(await screen.findByRole('option', { name: /Ada Lovelace/ }))
    expect(onChange).toHaveBeenCalledWith(ADA)
  })

  it('lists everyone on open when it browses, and narrows as you type', async () => {
    const user = userEvent.setup()
    const { box } = picker({ browse: true })
    await user.click(box)
    expect(await screen.findByRole('option', { name: /Ada Lovelace/ })).toBeTruthy()
    expect(screen.getByRole('option', { name: /Grace Hopper/ })).toBeTruthy()
    await user.type(box, 'gr')
    await screen.findByRole('option', { name: /Grace Hopper/ })
    expect(screen.queryByRole('option', { name: /Ada Lovelace/ })).toBeNull()
  })

  it('asks for two letters when it does not browse', async () => {
    const user = userEvent.setup()
    const { box } = picker()
    await user.click(box)
    expect(await screen.findByText('Type at least 2 letters of a name or email.')).toBeTruthy()
  })

  it('shows a taken person with the reason and does not let them be picked', async () => {
    const user = userEvent.setup()
    const { onChange, box } = picker({ taken: (p) => (p.id === 'u2' ? 'Already a member' : null) })
    await user.type(box, 'grace')
    const option = await screen.findByRole('option', { name: /Already a member/ })
    expect(option).toHaveAttribute('aria-disabled', 'true')
    await user.click(option)
    expect(onChange).not.toHaveBeenCalled()
  })

  it('offers an invite only for an address on an allowed domain', async () => {
    const user = userEvent.setup()
    const onInvite = vi.fn()
    const { box } = picker({ invite: { domains: ['example.com'], onInvite } })
    await user.type(box, 'linus')
    await user.click(await screen.findByRole('option', { name: 'Invite linus@example.com' }))
    expect(onInvite).toHaveBeenCalledWith('linus@example.com')
    expect(invitableEmail('linus@elsewhere.org', ['example.com'])).toBeNull()
  })

  it('still offers the invite when the search fails', async () => {
    const user = userEvent.setup()
    const onInvite = vi.fn()
    const { box } = picker({
      search: () => Promise.reject(new Error('down')),
      invite: { domains: [], onInvite },
    })
    await user.type(box, 'linus@example.com')
    await user.click(await screen.findByRole('option', { name: 'Invite linus@example.com' }))
    expect(onInvite).toHaveBeenCalledWith('linus@example.com')
  })
})
