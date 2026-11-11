import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { formatTimestamp } from '../../../patterns'
import { MentionPanel } from './MentionPanel'
import { UNAVAILABLE_MESSAGE } from './Unavailable'
import {
  NOW,
  RoutedProviders as Providers,
  currentApi,
  json,
  notification,
  stubApi,
} from './testSupport'

afterEach(() => vi.unstubAllGlobals())

const THREAD_PATH = '/api/artifacts/art_7/comments/th_41'
const THREAD = {
  id: 'th_41',
  author_name: 'Marek Svoboda',
  created_at: '2026-10-08T09:00:00Z',
  body: 'Can @Jana check the **Q3 forecast** before Friday?',
  replies: [
    {
      id: 'rp_1',
      author_name: 'Jana Nováková',
      created_at: '2026-10-08T10:30:00Z',
      body: 'On it.',
    },
  ],
}

function renderPanel(onMarkRead = vi.fn(), openUrl: string | null = notification().url ?? null) {
  render(
    <Providers>
      <MentionPanel
        api={currentApi()}
        item={notification()}
        artifactId="art_7"
        threadId="th_41"
        openUrl={openUrl}
        now={NOW}
        onMarkRead={onMarkRead}
      />
    </Providers>,
  )
  return onMarkRead
}

describe('MentionPanel', () => {
  it('shows the artifact title, the thread and its replies with author and time', async () => {
    stubApi({ [`GET ${THREAD_PATH}`]: () => json(THREAD) })
    renderPanel()
    expect(await screen.findByRole('heading', { name: 'Q3 revenue plan' })).toBeInTheDocument()
    expect(screen.getByText('Marek Svoboda mentioned you in a comment')).toBeInTheDocument()
    expect(screen.getByText('Q3 forecast').tagName).toBe('STRONG')
    expect(screen.getByText('Jana Nováková')).toBeInTheDocument()
    expect(screen.getByText('On it.')).toBeInTheDocument()
    expect(screen.getByText(formatTimestamp(THREAD.created_at, { now: NOW }))).toBeInTheDocument()
  })

  it('never renders raw HTML from a comment', async () => {
    stubApi({
      [`GET ${THREAD_PATH}`]: () =>
        json({ ...THREAD, body: 'hello <img src=x onerror=alert(1)> <script>alert(2)</script>' }),
    })
    renderPanel()
    await screen.findByText(/hello/)
    expect(document.querySelector('img[src="x"]')).toBeNull()
    expect(document.querySelector('script')).toBeNull()
  })

  it('opens the document in a new tab and marks the item read', async () => {
    stubApi({ [`GET ${THREAD_PATH}`]: () => json(THREAD) })
    const onMarkRead = renderPanel()
    const link = await screen.findByRole('link', {
      name: /^Open in document\s?\(opens in a new tab\)$/,
    })
    expect(link).toHaveAttribute(
      'href',
      'https://reader.example.com/p/sh_9f2/review#rv-thread-th_41',
    )
    expect(link).toHaveAttribute('target', '_blank')
    link.addEventListener('click', (event) => event.preventDefault())
    await userEvent.click(link)
    expect(onMarkRead).toHaveBeenCalledTimes(1)
  })

  it('omits the open button when the notification has no link', async () => {
    stubApi({ [`GET ${THREAD_PATH}`]: () => json(THREAD) })
    renderPanel(vi.fn(), null)
    await screen.findByRole('heading', { name: 'Q3 revenue plan' })
    expect(
      screen.queryByRole('link', { name: /^Open in document\s?\(opens in a new tab\)$/ }),
    ).toBeNull()
  })

  it.each([403, 404])('falls back to the lost-access message on %i', async (status) => {
    stubApi({
      [`GET ${THREAD_PATH}`]: () => json({ detail: { error: 'artifact_not_found' } }, status),
    })
    renderPanel()
    expect(await screen.findByText(UNAVAILABLE_MESSAGE)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Reply' })).toBeNull()
  })

  it('offers a retry when the thread fails to load for another reason', async () => {
    let calls = 0
    stubApi({
      [`GET ${THREAD_PATH}`]: () => (++calls === 1 ? json({ detail: 'boom' }, 500) : json(THREAD)),
    })
    renderPanel()
    await userEvent.click(await screen.findByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('heading', { name: 'Q3 revenue plan' })).toBeInTheDocument()
  })

  it('posts a reply, clears the box and reloads the thread', async () => {
    let replies = [...THREAD.replies]
    const calls = stubApi({
      [`GET ${THREAD_PATH}`]: () => json({ ...THREAD, replies }),
      [`POST ${THREAD_PATH}/replies`]: async (request) => {
        const body = (await request.json()) as { body: string }
        replies = [
          ...replies,
          {
            id: 'rp_2',
            author_name: 'You',
            created_at: '2026-10-08T12:00:00Z',
            body: body.body,
          },
        ]
        return json(replies[replies.length - 1], 201)
      },
    })
    renderPanel()
    const box = await screen.findByRole('textbox', { name: 'Reply' })
    const send = screen.getByRole('button', { name: 'Reply' })
    expect(send).toHaveAttribute('aria-disabled', 'true')
    await userEvent.type(box, 'Friday works for me')
    await userEvent.click(screen.getByRole('button', { name: 'Reply' }))
    expect(await screen.findByText('Friday works for me', { selector: 'p' })).toBeInTheDocument()
    expect(box).toHaveValue('')
    expect(calls.find((call) => call.method === 'POST')?.body).toEqual({
      body: 'Friday works for me',
    })
  })

  it('finds the thread of a reply mention and replies to it', async () => {
    const calls = stubApi({
      'GET /api/artifacts/art_7/comments': () => json({ data: [THREAD], counts: {}, scope: 'all' }),
      [`POST ${THREAD_PATH}/replies`]: () => json({ id: 'rp_9', body: 'ok' }, 201),
    })
    render(
      <Providers>
        <MentionPanel
          api={currentApi()}
          item={notification()}
          artifactId="art_7"
          threadId={null}
          replyId="rp_1"
          openUrl={null}
          now={NOW}
          onMarkRead={vi.fn()}
        />
      </Providers>,
    )
    expect(await screen.findByText('On it.')).toBeInTheDocument()
    await userEvent.type(screen.getByRole('textbox', { name: 'Reply' }), 'Thanks')
    await userEvent.click(screen.getByRole('button', { name: 'Reply' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
  })

  it.each([
    [403, "You can't reply to this thread."],
    [500, "Your reply couldn't be sent. Try again."],
  ])('keeps the draft and explains a %i on reply', async (status, message) => {
    stubApi({
      [`GET ${THREAD_PATH}`]: () => json(THREAD),
      [`POST ${THREAD_PATH}/replies`]: () => json({ detail: 'nope' }, status),
    })
    renderPanel()
    const box = await screen.findByRole('textbox', { name: 'Reply' })
    await userEvent.type(box, 'Friday works for me')
    await userEvent.click(screen.getByRole('button', { name: 'Reply' }))
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent(message))
    expect(box).toHaveValue('Friday works for me')
  })
})
