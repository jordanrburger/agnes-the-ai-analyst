import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { formatTimestamp } from '../../../patterns'
import { SharePanel } from './SharePanel'
import { UNAVAILABLE_MESSAGE } from './Unavailable'
import { NOW, Providers, currentApi, json, notification, stubApi } from './testSupport'

afterEach(() => vi.unstubAllGlobals())

const ITEM = notification({
  kind: 'artifact_share',
  title: 'Q3 revenue plan',
  body: 'Shared with you · Jana Nováková · Editor',
  url: 'https://reader.example.com/p/sh_9f2',
})

function renderPanel(onViewDetails = vi.fn(), onMarkRead = vi.fn(), item = ITEM) {
  const { container } = render(
    <Providers>
      <SharePanel
        api={currentApi()}
        item={item}
        artifactId="art_7"
        openUrl={ITEM.url ?? null}
        now={NOW}
        onMarkRead={onMarkRead}
        onViewDetails={onViewDetails}
      />
    </Providers>,
  )
  return { onViewDetails, onMarkRead, container }
}

describe('SharePanel', () => {
  it('says who shared what, what you can do and when it changed, with the summary', async () => {
    stubApi({
      'GET /api/artifacts/art_7': () =>
        json({
          id: 'art_7',
          title: 'Q3 revenue plan',
          head_summary: 'Revenue by region with the forecast for next quarter.',
          updated_at: '2026-10-07T12:00:00Z',
        }),
    })
    const { container } = renderPanel()
    expect(
      await screen.findByRole('heading', {
        name: 'Jana Nováková shared Q3 revenue plan with you',
      }),
    ).toBeInTheDocument()
    const when = formatTimestamp('2026-10-07T12:00:00Z', { now: NOW })
    expect(
      screen.getByText(
        (_, el) => el?.tagName === 'P' && el.textContent === `You can edit · updated ${when}`,
      ),
    ).toBeInTheDocument()
    expect(
      screen.getByText('Revenue by region with the forecast for next quarter.'),
    ).toBeInTheDocument()
    expect(container.querySelector('[data-kind-tile]')).not.toBeNull()
    expect(container.querySelector('[data-artifact-cover]')).toBeNull()
  })

  it.each([
    ['Shared with you · Jana Nováková · Commenter', 'You can comment'],
    ['Shared with you · Jana Nováková · Reader', 'You can read'],
  ])('words the role in %s as %s', async (body, words) => {
    stubApi({ 'GET /api/artifacts/art_7': () => json({ id: 'art_7', title: 'Q3 revenue plan' }) })
    renderPanel(vi.fn(), vi.fn(), notification({ ...ITEM, body }))
    expect(await screen.findByText(words)).toBeInTheDocument()
  })

  it('shows the cover as a thumbnail when the artifact has one', async () => {
    stubApi({
      'GET /api/artifacts/art_7': () =>
        json({
          id: 'art_7',
          title: 'Q3 revenue plan',
          cover_url: '/api/artifacts/art_7/cover?h=abc',
          cover_source: 'author',
        }),
    })
    const { container } = renderPanel()
    await screen.findByRole('heading', { name: 'Jana Nováková shared Q3 revenue plan with you' })
    const cover = container.querySelector('[data-artifact-cover]')
    expect(cover).toHaveAttribute('src', '/api/artifacts/art_7/cover?h=abc')
    expect(container.querySelector('[data-kind-tile]')).toBeNull()
  })

  it('keeps the kind tile for a generated cover', async () => {
    stubApi({
      'GET /api/artifacts/art_7': () =>
        json({
          id: 'art_7',
          title: 'Q3 revenue plan',
          cover_url: '/api/artifacts/art_7/cover?h=abc',
          cover_source: 'generated',
        }),
    })
    const { container } = renderPanel()
    await screen.findByRole('heading', { name: 'Jana Nováková shared Q3 revenue plan with you' })
    expect(container.querySelector('[data-artifact-cover]')).toBeNull()
    expect(container.querySelector('[data-kind-tile]')).not.toBeNull()
  })

  it('opens the reader in a new tab and the in-app details in the pane', async () => {
    stubApi({ 'GET /api/artifacts/art_7': () => json({ title: 'Q3 revenue plan' }) })
    const { onViewDetails, onMarkRead } = renderPanel()
    const open = await screen.findByRole('link', { name: /^Open\s?\(opens in a new tab\)$/ })
    expect(open).toHaveAttribute('href', 'https://reader.example.com/p/sh_9f2')
    expect(open).toHaveAttribute('target', '_blank')
    open.addEventListener('click', (event) => event.preventDefault())
    await userEvent.click(open)
    expect(onMarkRead).toHaveBeenCalledTimes(1)
    await userEvent.click(screen.getByRole('button', { name: 'View details' }))
    expect(onViewDetails).toHaveBeenCalledTimes(1)
  })

  it.each([403, 404])('falls back to the lost-access message on %i', async (status) => {
    stubApi({ 'GET /api/artifacts/art_7': () => json({ detail: 'gone' }, status) })
    renderPanel()
    expect(await screen.findByText(UNAVAILABLE_MESSAGE)).toBeInTheDocument()
  })

  it('offers a retry on a server error', async () => {
    stubApi({ 'GET /api/artifacts/art_7': () => json({ detail: 'boom' }, 500) })
    renderPanel()
    expect(await screen.findByRole('button', { name: 'Try again' })).toBeInTheDocument()
  })
})
