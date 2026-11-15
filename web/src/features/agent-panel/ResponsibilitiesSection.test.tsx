import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { ResponsibilitiesSection } from './ResponsibilitiesSection'

const HINT = 'Agents can propose responsibilities once agent conversations are on.'

function show(props: {
  canPropose: boolean
  isAdmin?: boolean
  missing?: ('conversations' | 'chat_setup')[]
}) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ResponsibilitiesSection agentId="a1" items={[]} canEdit {...props} />
    </QueryClientProvider>,
  )
}

afterEach(() => {
  document.body.innerHTML = ''
})

describe('ResponsibilitiesSection proposal hint', () => {
  it('shows the hint while agents cannot propose and hides it once they can', () => {
    show({ canPropose: false, missing: ['conversations'] })
    expect(screen.getByText(HINT)).toBeTruthy()
    expect(screen.queryByRole('link', { name: 'Open settings' })).toBeNull()
  })

  it('names what is off and links an admin to the first setting that is off', () => {
    show({ canPropose: false, isAdmin: true, missing: ['conversations'] })
    expect(screen.getByText(HINT)).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Open settings' }).getAttribute('href')).toBe(
      '/admin/server-config/server#setting-features-agent-conversations-enabled',
    )
    document.body.innerHTML = ''
    show({ canPropose: false, isAdmin: true, missing: ['chat_setup'] })
    expect(
      screen.getByText('Agents can propose responsibilities once agent chat setup is on.'),
    ).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Open settings' }).getAttribute('href')).toBe(
      '/admin/server-config/ai#setting-features-agent-chat-setup',
    )
    document.body.innerHTML = ''
    show({ canPropose: false, isAdmin: true, missing: ['conversations', 'chat_setup'] })
    expect(
      screen.getByText(
        'Agents can propose responsibilities once agent conversations and agent chat setup are on.',
      ),
    ).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Open settings' }).getAttribute('href')).toBe(
      '/admin/server-config/server#setting-features-agent-conversations-enabled',
    )
  })

  it('hides the hint while agents can propose', () => {
    show({ canPropose: true })
    expect(screen.queryByText(HINT)).toBeNull()
  })
})
