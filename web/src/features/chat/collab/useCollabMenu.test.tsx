import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApiClient, type ApiClient } from '../../../api/client'
import {
  expectAtField,
  fieldRefusal,
  json,
  renderWithQuery,
  stubRoutes,
} from '../../../test-field-errors'
import { useCollabMenu } from './useCollabMenu'

vi.mock('@tanstack/react-router', async (original) => ({
  ...(await original<typeof import('@tanstack/react-router')>()),
  useNavigate: () => () => undefined,
  useRouteContext: () => ({
    bootstrap: { csrf_token: 'csrf-test', flags: { guards: { collaborative_sessions: true } } },
  }),
}))

const routes = stubRoutes()

const Menu = ({ api }: { api: ApiClient }) => {
  const { items, dialogs } = useCollabMenu({ api, chatId: 'c1', title: 'Pricing chat' })
  return (
    <>
      {items.map((item) => (
        <button key={item.label} type="button" onClick={item.onSelect}>
          {item.label}
        </button>
      ))}
      {dialogs}
    </>
  )
}

const scrolled = vi.fn()

afterEach(() => scrolled.mockReset())

async function start() {
  Element.prototype.scrollIntoView = scrolled
  routes.set('GET /api/v1/collaborative-sessions', () =>
    json({ sessions: [], invitations: [], my_sharing_rules: 'Only pricing questions.' }),
  )
  routes.set('GET /api/v1/me/harness-options', () =>
    json({ connections: [], tables: 0, collections: 0, skills: 0, decision_function_ready: true }),
  )
  const user = userEvent.setup()
  renderWithQuery(<Menu api={createApiClient('csrf-test', 'http://localhost')} />)
  await user.click(await screen.findByRole('button', { name: 'Make collaborative' }))
  await user.click(await screen.findByRole('checkbox', { name: /I lend what I picked/ }))
  await user.click(screen.getByRole('button', { name: 'Start the session' }))
}

describe('Make collaborative dialog', () => {
  it('shows a refusal about the title under the title and scrolls it into view', async () => {
    routes.set('POST /api/v1/collaborative-sessions', () =>
      fieldRefusal('title', 'String should have at most 400 characters'),
    )
    await start()
    const title = screen.getByLabelText('Title')
    await expectAtField(title, 'String should have at most 400 characters.')
    expect(scrolled.mock.contexts).toContain(title)
  })

  it('shows a coded refusal of the guard rails under the guard rails', async () => {
    routes.set('POST /api/v1/collaborative-sessions', () =>
      json({ detail: { code: 'guard_rails_contains_secret' } }, 422),
    )
    await start()
    await expectAtField(
      screen.getByLabelText('Your guard rails'),
      'Your guard rails look like they contain a password or key. Remove it.',
    )
  })

  it('keeps a refusal that names no field at the form, readable', async () => {
    routes.set('POST /api/v1/collaborative-sessions', () =>
      json({ detail: { code: 'conversation_already_promoted' } }, 409),
    )
    await start()
    expect(
      await screen.findByText('This chat is already a Collaborative Session.'),
    ).toBeInTheDocument()
    expect(scrolled).not.toHaveBeenCalled()
  })
})
