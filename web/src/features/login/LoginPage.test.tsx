import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ApiClient } from '../../api/client'
import { EmailLoginPage } from './EmailLoginPage'
import { LoginPage } from './LoginPage'

const PROVIDERS = [
  { name: 'google', label: 'Google', url: '/login/google', variant: 'primary' },
] as const

function renderLoginPage(error: string | null) {
  render(
    <LoginPage
      instanceName="Acme"
      operator=""
      logoSvg=""
      hiddenFeatures={[]}
      providers={PROVIDERS}
      error={error}
    />,
  )
}

describe('LoginPage', () => {
  it('shows a sign-in error in an alert', () => {
    const error = 'provider list failed'
    renderLoginPage(error)
    expect(screen.getByRole('alert')).toHaveTextContent(error)
  })

  it('has one main heading and no nested main landmark', () => {
    renderLoginPage(null)
    expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1)
    expect(screen.queryByRole('main')).toBeNull()
  })

  it('shows no alert without an error', () => {
    renderLoginPage(null)
    expect(screen.queryByRole('alert')).toBeNull()
  })
})

describe('EmailLoginPage', () => {
  afterEach(() => vi.restoreAllMocks())

  function clientReturning(data: unknown) {
    const POST = vi.fn().mockResolvedValue({ data, response: new Response() })
    return { api: { POST } as unknown as ApiClient, POST }
  }

  it('sends the entered email and shows where the link went', async () => {
    const { api, POST } = clientReturning({
      sent: { email: 'ann@acme.com', console_mode: false, magic_url: null, expires_minutes: 60 },
    })
    render(
      <EmailLoginPage
        api={api}
        instanceName="Acme"
        next="/home"
        allowedDomains={['acme.com']}
        sent={false}
      />,
    )

    await userEvent.type(screen.getByRole('textbox'), 'ann@acme.com')
    await userEvent.click(screen.getByRole('button'))

    expect(POST).toHaveBeenCalledWith(
      '/auth/email/send-link/web',
      expect.objectContaining({ body: { email: 'ann@acme.com', next: '/home' } }),
    )
    expect(await screen.findByText('Check Your Email')).toBeTruthy()
    expect(screen.getByText(/expires in 60 minutes/)).toBeTruthy()
  })

  it('does not send without an email', async () => {
    const { api, POST } = clientReturning({})
    render(
      <EmailLoginPage
        api={api}
        instanceName="Acme"
        next="/home"
        allowedDomains={[]}
        sent={false}
      />,
    )

    await userEvent.click(screen.getByRole('button'))

    expect(POST).not.toHaveBeenCalled()
  })
})
