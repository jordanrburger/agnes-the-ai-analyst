import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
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

  it('shows no alert without an error', () => {
    renderLoginPage(null)
    expect(screen.queryByRole('alert')).toBeNull()
  })
})

describe('EmailLoginPage', () => {
  afterEach(() => vi.restoreAllMocks())

  it('posts the entered email natively', async () => {
    const submit = vi.spyOn(HTMLFormElement.prototype, 'submit').mockImplementation(() => {})
    render(<EmailLoginPage instanceName="Acme" next="/home" allowedDomains={['acme.com']} />)

    await userEvent.type(screen.getByRole('textbox'), 'ann@acme.com')
    await userEvent.click(screen.getByRole('button'))

    expect(submit).toHaveBeenCalledOnce()
    const form = screen.getByRole('form')
    expect(form instanceof HTMLFormElement && new FormData(form).get('email')).toBe('ann@acme.com')
  })

  it('does not post without an email', async () => {
    const submit = vi.spyOn(HTMLFormElement.prototype, 'submit').mockImplementation(() => {})
    render(<EmailLoginPage instanceName="Acme" next="/home" allowedDomains={[]} />)

    await userEvent.click(screen.getByRole('button'))

    expect(submit).not.toHaveBeenCalled()
  })
})
