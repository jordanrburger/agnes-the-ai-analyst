import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ApiClient } from '../../api/client'
import { SignInPage } from '../../patterns/SignInPage'
import { EmailLinkForm } from './EmailLinkSignIn'
import { PasswordSignIn } from './PasswordSignIn'
import { ProviderButtons } from './ProviderButtons'

const PROVIDERS = [
  { name: 'google', label: 'Continue with Google', url: '/login/google', variant: 'primary' },
] as const

function renderSignIn(error: string | null) {
  render(
    <main>
      <SignInPage title="Good afternoon" description="Sign in to continue to Acme." error={error}>
        <ProviderButtons providers={PROVIDERS} />
      </SignInPage>
    </main>,
  )
}

function inRouter(node: React.ReactNode) {
  const router = createRouter({
    routeTree: createRootRoute({ component: () => <main>{node}</main> }),
    history: createMemoryHistory({ initialEntries: ['/'] }),
  })
  render(<RouterProvider router={router} />)
}

describe('SignInPage', () => {
  it('shows a sign-in error in an alert', () => {
    const error = 'provider list failed'
    renderSignIn(error)
    expect(screen.getByRole('alert')).toHaveTextContent(error)
  })

  it('adds no main landmark inside the shell main and has one h1', () => {
    renderSignIn(null)
    expect(screen.getAllByRole('main')).toHaveLength(1)
    expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1)
  })

  it('shows no alert without an error', () => {
    renderSignIn(null)
    expect(screen.queryByRole('alert')).toBeNull()
  })
})

describe('PasswordSignIn', () => {
  it('keeps one h1 and one main with the password form', async () => {
    inRouter(
      <SignInPage title="Sign in with password">
        <PasswordSignIn
          api={{} as ApiClient}
          mode="signin"
          next=""
          csrfToken="token"
          googleUrl={null}
          onRequested={vi.fn()}
        />
      </SignInPage>,
    )
    await screen.findByRole('heading', { level: 1 })
    expect(screen.getAllByRole('main')).toHaveLength(1)
    expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1)
  })
})

describe('EmailLinkForm', () => {
  afterEach(() => vi.restoreAllMocks())

  function clientReturning(data: unknown) {
    const POST = vi.fn().mockResolvedValue({ data, response: new Response() })
    return { api: { POST } as unknown as ApiClient, POST }
  }

  it('sends the entered email and reports where the link went', async () => {
    const sent = {
      email: 'ann@acme.com',
      console_mode: false,
      magic_url: null,
      expires_minutes: 60,
    }
    const { api, POST } = clientReturning({ sent })
    const onSent = vi.fn()
    inRouter(<EmailLinkForm api={api} next="/home" allowedDomains={['acme.com']} onSent={onSent} />)

    await userEvent.type(await screen.findByRole('textbox'), 'ann@acme.com')
    await userEvent.click(screen.getByRole('button', { name: 'Send sign-in link' }))

    expect(POST).toHaveBeenCalledWith(
      '/auth/email/send-link/web',
      expect.objectContaining({ body: { email: 'ann@acme.com', next: '/home' } }),
    )
    expect(onSent).toHaveBeenCalledWith(sent)
  })

  it('does not send without an email', async () => {
    const { api, POST } = clientReturning({})
    inRouter(<EmailLinkForm api={api} next="/home" allowedDomains={[]} onSent={vi.fn()} />)

    await userEvent.click(await screen.findByRole('button', { name: 'Send sign-in link' }))

    expect(POST).not.toHaveBeenCalled()
  })
})

describe('signInName', () => {
  it('names the product when the instance has no name of its own', async () => {
    const { signInName } = await import('./api')
    expect(signInName({ instance_name: '' })).toBe('Agnes')
    expect(signInName(undefined)).toBe('Agnes')
    expect(signInName({ instance_name: 'Northwind' })).toBe('Northwind')
  })
})
