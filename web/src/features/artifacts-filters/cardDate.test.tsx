import { TooltipProvider } from '@keboola/design'
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ArtifactCard, type RowContext } from './columns'
import type { ArtifactRowData } from './types'

const noop = () => undefined
const DAY = 86_400_000

const row: ArtifactRowData = {
  id: 'a1',
  title: 'Invoice approval',
  content_kind: 'document',
  url: null,
  owner_user_id: 'me',
  owner_email: 'me@example.com',
  owner_name: 'Me',
  created_at: new Date(Date.now() - 60 * DAY).toISOString(),
  updated_at: new Date(Date.now() - 2 * DAY).toISOString(),
} as ArtifactRowData

function card(
  cardDate?: RowContext['cardDate'],
  extra: Partial<RowContext> = {},
  preview: boolean = true,
) {
  const ctx: RowContext = {
    me: 'me',
    look: true,
    cardDate,
    checked: new Set(),
    onCheck: noop,
    detailsHref: () => '/a/a1',
    onWatch: noop,
    onCopyLink: noop,
    onSetStatus: noop,
    onTrash: noop,
    onRestore: noop,
    ...extra,
  }
  render(
    <TooltipProvider>
      <ArtifactCard row={row} ctx={ctx} preview={preview ? <div /> : undefined} />
    </TooltipProvider>,
  )
}

describe('card date', () => {
  it('shows when it was last edited by default', () => {
    card()
    expect(screen.getByText('2 days ago')).toBeTruthy()
    expect(screen.queryByText('Created 60 days ago')).toBeNull()
  })

  it('shows when it was created while the list is ordered by creation', () => {
    card('created')
    expect(screen.getByText('Created 60 days ago')).toBeTruthy()
    expect(screen.queryByText('2 days ago')).toBeNull()
  })

  it('does not repeat the creation date when the Created field is also shown', () => {
    card('created', { show: () => true })
    expect(
      screen.getAllByText(/^Created /).filter((el) => !el.className.includes('sr-only')),
    ).toHaveLength(1)
  })

  it('keeps the Created field when Edited is hidden', () => {
    card('created', { show: (field) => field !== 'edited' })
    expect(screen.getAllByText(/Created/).length).toBeGreaterThan(0)
  })

  it('keeps the Created field on a card without a cover when Edited is hidden', () => {
    card('created', { look: false, show: (field) => field !== 'edited' }, false)
    expect(document.body.textContent).toMatch(/Created/)
  })

  it('shows the creation date on a card without a cover too', () => {
    card('created', { look: false }, false)
    expect(screen.getByText(/Created/)).toBeTruthy()
    expect(document.body.textContent).not.toMatch(/Created [a-z]{3} \d/)
  })
})
