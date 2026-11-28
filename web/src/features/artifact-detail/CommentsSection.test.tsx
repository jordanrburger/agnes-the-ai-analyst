import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import {
  expectAtField,
  fieldRefusal,
  json,
  renderWithQuery,
  stubRoutes,
} from '../../test-field-errors'
import { artifactDetailApi } from './api'
import { CommentsSection } from './CommentsSection'

vi.mock('@tanstack/react-router', async (original) => ({
  ...(await original<typeof import('@tanstack/react-router')>()),
  useRouteContext: () => ({ bootstrap: { csrf_token: 'csrf-test' } }),
}))

const routes = stubRoutes()

function mount() {
  routes.set('GET /api/artifacts/a1/comments', () =>
    json({
      data: [],
      counts: { open: 0, addressed: 0, dismissed: 0 },
      scope: 'all',
      may_comment: true,
      may_moderate: false,
    }),
  )
  renderWithQuery(
    <CommentsSection
      client={artifactDetailApi(createApiClient('csrf-test', 'http://localhost'))}
      artifactId="a1"
      canModerate={false}
      trashed={false}
      head={2}
      foldUrl={null}
      commentsVisible
      reviewUrl={null}
      liveVersions={[2]}
      onChanged={() => undefined}
    />,
  )
}

async function post(title: string) {
  const user = userEvent.setup()
  await user.type(await screen.findByLabelText('Title (optional)'), title)
  await user.type(screen.getByLabelText('Comment (Markdown)'), 'Looks good')
  await user.click(screen.getByRole('button', { name: 'Post' }))
}

describe('CommentsSection document comment form', () => {
  it('shows a refusal about the title under the title', async () => {
    mount()
    routes.set('POST /api/artifacts/a1/comments', () =>
      fieldRefusal('title', 'String should have at most 200 characters'),
    )
    await post('Round 1')
    await expectAtField(
      screen.getByLabelText('Title (optional)'),
      'String should have at most 200 characters.',
    )
  })

  it('keeps a refusal that names no field at the form, readable', async () => {
    mount()
    routes.set('POST /api/artifacts/a1/comments', () =>
      json({ detail: { error: 'too_many_requests' } }, 429),
    )
    await post('Round 1')
    expect(
      await screen.findByText(
        'Could not post the comment: Too many requests in a short time. Wait a moment and try again.',
      ),
    ).toBeInTheDocument()
  })
})
