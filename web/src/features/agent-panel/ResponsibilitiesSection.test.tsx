import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { ResponsibilitiesSection } from './ResponsibilitiesSection'

const HINT = 'Agents can propose responsibilities once agent conversations are on.'

function show(props: { canPropose: boolean; isAdmin?: boolean }) {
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
    show({ canPropose: false })
    expect(screen.getByText(HINT)).toBeTruthy()
    expect(screen.queryByRole('link', { name: 'Open settings' })).toBeNull()
  })

  it('links an admin to the settings', () => {
    show({ canPropose: false, isAdmin: true })
    expect(screen.getByRole('link', { name: 'Open settings' }).getAttribute('href')).toBe(
      '/admin/server-config/ai#setting-features-agent-chat-setup',
    )
  })

  it('hides the hint while agents can propose', () => {
    show({ canPropose: true })
    expect(screen.queryByText(HINT)).toBeNull()
  })
})
