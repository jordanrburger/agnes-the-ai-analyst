import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { ResponsibilitiesSection } from './ResponsibilitiesSection'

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
  it('offers an admin the settings that are off, and nobody else', () => {
    show({ canPropose: false, isAdmin: true, missing: ['conversations'] })
    expect(screen.getByRole('link', { name: 'Open settings' }).getAttribute('href')).toContain(
      'agent-conversations',
    )
    document.body.innerHTML = ''
    show({ canPropose: false, missing: ['conversations'] })
    expect(screen.queryByRole('link', { name: 'Open settings' })).toBeNull()
    document.body.innerHTML = ''
    show({ canPropose: true, isAdmin: true })
    expect(screen.queryByRole('link', { name: 'Open settings' })).toBeNull()
  })
})
