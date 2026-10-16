import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { EmailLoginPage } from './EmailLoginPage'
import { LoginPage } from './LoginPage'

const PROVIDERS = [
  { name: 'google', label: 'Sign in with Google', url: '/login/google', variant: 'primary' },
] as const

describe('LoginPage', () => {
  it('shows a sign-in error in an alert above the providers', () => {
    render(
      <LoginPage
        instanceName="Acme"
        operator=""
        logoSvg=""
        hiddenFeatures={[]}
        providers={PROVIDERS}
        error="Sign-in options could not be loaded. Reload the page to try again."
      />,
    )
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Sign-in options could not be loaded. Reload the page to try again.',
    )
    expect(screen.getByRole('link', { name: 'Sign in with Google' })).toHaveAttribute(
      'href',
      '/login/google',
    )
  })

  it('shows no alert without an error', () => {
    render(
      <LoginPage
        instanceName="Acme"
        operator=""
        logoSvg=""
        hiddenFeatures={[]}
        providers={PROVIDERS}
        error={null}
      />,
    )
    expect(screen.queryByRole('alert')).toBeNull()
  })
})

describe('EmailLoginPage', () => {
  afterEach(() => vi.restoreAllMocks())

  it('posts the email natively to the send-link route', async () => {
    const submit = vi.spyOn(HTMLFormElement.prototype, 'submit').mockImplementation(() => {})
    render(<EmailLoginPage instanceName="Acme" next="/home" allowedDomains={['acme.com']} />)

    await userEvent.type(screen.getByLabelText('Email Address'), 'ann@acme.com')
    await userEvent.click(screen.getByRole('button', { name: 'Send Sign-In Link' }))

    expect(submit).toHaveBeenCalledOnce()
    const form = screen.getByRole('form', { name: 'Send sign-in link' })
    expect(form).toHaveAttribute('method', 'POST')
    expect(form).toHaveAttribute('action', '/auth/email/send-link/web')
    expect(new FormData(form as HTMLFormElement).get('email')).toBe('ann@acme.com')
  })

  it('does not post without an email', async () => {
    const submit = vi.spyOn(HTMLFormElement.prototype, 'submit').mockImplementation(() => {})
    render(<EmailLoginPage instanceName="Acme" next="/home" allowedDomains={[]} />)

    await userEvent.click(screen.getByRole('button', { name: 'Send Sign-In Link' }))

    expect(submit).not.toHaveBeenCalled()
    expect(await screen.findByText('Enter your email address')).toBeInTheDocument()
  })
})
