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

function renderPanel(onViewDetails = vi.fn(), onMarkRead = vi.fn()) {
  render(
    <Providers>
      <SharePanel
        api={currentApi()}
        item={ITEM}
        artifactId="art_7"
        openUrl={ITEM.url ?? null}
        now={NOW}
        onMarkRead={onMarkRead}
        onViewDetails={onViewDetails}
      />
    </Providers>,
  )
  return { onViewDetails, onMarkRead }
}

describe('SharePanel', () => {
  it('shows the title, who shared it, the role and a short preview', async () => {
    stubApi({
      'GET /api/artifacts/art_7': () =>
        json({
          title: 'Q3 revenue plan',
          head_summary: 'Revenue by region with the forecast for next quarter.',
          updated_at: '2026-10-07T12:00:00Z',
        }),
    })
    renderPanel()
    expect(await screen.findByRole('heading', { name: 'Q3 revenue plan' })).toBeInTheDocument()
    expect(screen.getByText('Jana Nováková shared this with you')).toBeInTheDocument()
    expect(
      screen.getByText('Revenue by region with the forecast for next quarter.'),
    ).toBeInTheDocument()
    expect(screen.getByText('Editor')).toBeInTheDocument()
    expect(
      screen.getByText(formatTimestamp('2026-10-07T12:00:00Z', { now: NOW })),
    ).toBeInTheDocument()
  })

  it('opens the reader in a new tab and the in-app details in the pane', async () => {
    stubApi({ 'GET /api/artifacts/art_7': () => json({ title: 'Q3 revenue plan' }) })
    const { onViewDetails, onMarkRead } = renderPanel()
    const open = await screen.findByRole('link', { name: 'Open' })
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
