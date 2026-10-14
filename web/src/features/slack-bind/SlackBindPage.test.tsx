import { createMemoryHistory } from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'
import { SlackBindPage } from './SlackBindPage'

describe('SlackBindPage', () => {
  it('redeems the code on confirm', async () => {
    const bind = vi.fn().mockResolvedValue('ok')
    render(<SlackBindPage brand="Agnes" email="a@example.com" code="123456" bind={bind} />)
    fireEvent.click(screen.getByRole('button'))
    await waitFor(() => expect(bind).toHaveBeenCalledWith('123456'))
  })

  it('never calls the API without a code', () => {
    const bind = vi.fn()
    render(<SlackBindPage brand="Agnes" email="a@example.com" code={null} bind={bind} />)
    expect(bind).not.toHaveBeenCalled()
  })

  it('hands the page an all-digit code from the Slack link as text', async () => {
    const path = '/slack/bind?code=908528'
    const bootstrap: Bootstrap = {
      user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: false },
      csrf_token: 'tok',
      instance: { name: 'Agnes', brand: 'Agnes' },
      route: path,
      routes: [{ path: '/slack/bind', spa: true }],
    }
    const router = createAppRouter(
      bootstrap,
      createApiClient('tok', 'http://localhost'),
      createMemoryHistory({ initialEntries: [path] }),
    )
    await router.load()
    const match = router.state.matches.find((m) => m.routeId === '/slack/bind')
    expect(match?.search).toEqual({ code: '908528' })
  })
})
