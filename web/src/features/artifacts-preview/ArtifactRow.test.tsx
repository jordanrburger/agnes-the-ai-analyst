import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { ArtifactRow } from './ArtifactRow'
import { ListHeader } from './ListHeader'
import type { ArtifactRowData, RowActions } from './types'

function makeRow(overrides: Partial<ArtifactRowData> = {}): ArtifactRowData {
  return {
    id: 'a1',
    title: 'Quarterly revenue review',
    owner_user_id: 'u-other',
    owner_name: 'Pavel Dolezal',
    access_label: 'everyone',
    updated_at: new Date().toISOString(),
    ...overrides,
  } as ArtifactRowData
}

function makeActions(): RowActions {
  return {
    onSelect: vi.fn(),
    onOpen: vi.fn(),
    onWatch: vi.fn(),
    onCopyLink: vi.fn(),
    onTopic: vi.fn(),
  }
}

function renderRow(
  row: ArtifactRowData,
  extra: {
    columns?: 'full' | 'compact'
    selected?: boolean
    currentUserId?: string | null
    actions?: RowActions
  } = {},
) {
  const actions = extra.actions ?? makeActions()
  render(
    <ul>
      <ArtifactRow
        row={row}
        columns={extra.columns ?? 'full'}
        selected={extra.selected ?? false}
        currentUserId={extra.currentUserId ?? null}
        actions={actions}
      />
    </ul>,
  )
  return { actions, item: screen.getByRole('listitem') }
}

describe('ArtifactRow', () => {
  it('renders the title as a one-line button carrying the full text in title', () => {
    const long = 'A very long artifact title '.repeat(10).trim()
    renderRow(makeRow({ title: long }))
    const button = screen.getByRole('button', { name: long })
    expect(button).toHaveAttribute('title', long)
    expect(button.style.whiteSpace).toBe('nowrap')
    expect(button.style.textOverflow).toBe('ellipsis')
  })

  it('shows no meta line when there is nothing to show', () => {
    renderRow(makeRow({ head_summary: 'Short summary' }))
    expect(screen.queryByText('Live data')).toBeNull()
    expect(screen.queryByText(/comment/)).toBeNull()
    expect(screen.queryByText(/^#/)).toBeNull()
    expect(screen.queryByText(/✦/)).toBeNull()
  })

  it('shows at most two topics and the other meta chips', () => {
    renderRow(
      makeRow({
        head_topics: ['pricing', 'security', 'onboarding'],
        data_mode: 'live',
        open_comments: 3,
        created_by_agent_name: 'Pricing agent',
      }),
    )
    expect(screen.getByText('#pricing')).toBeInTheDocument()
    expect(screen.getByText('#security')).toBeInTheDocument()
    expect(screen.queryByText('#onboarding')).toBeNull()
    expect(screen.getByText('Live data')).toBeInTheDocument()
    expect(screen.getByText('3 comments')).toBeInTheDocument()
    expect(screen.getByText('✦ Pricing agent')).toBeInTheDocument()
  })

  it('does not select the row when a topic chip is clicked', async () => {
    const { actions } = renderRow(makeRow({ head_topics: ['pricing'] }))
    await userEvent.click(screen.getByText('#pricing'))
    expect(actions.onTopic).toHaveBeenCalledWith('pricing')
    expect(actions.onSelect).not.toHaveBeenCalled()
  })

  it('mentions Public link only in the Access cell', () => {
    renderRow(makeRow({ access_label: 'public', data_mode: 'live', open_comments: 1 }))
    expect(screen.getAllByText('Public link')).toHaveLength(1)
  })

  it('shows You for own artifacts and the owner name otherwise', () => {
    const own = makeRow({ owner_user_id: 'me', owner_name: 'Petr S' })
    const { item } = renderRow(own, { currentUserId: 'me' })
    expect(within(item).getByText('You')).toBeInTheDocument()
    expect(within(item).queryByText('Petr S')).toBeNull()
  })

  it('shows the owner name for other people', () => {
    renderRow(makeRow(), { currentUserId: 'me' })
    expect(screen.getByText('Pavel Dolezal')).toBeInTheDocument()
    expect(screen.queryByText('You')).toBeNull()
  })

  it('prefers the search snippet over the summary', () => {
    renderRow(
      makeRow({
        head_summary: 'Plain summary',
        search_snippet: 'revenue <mark>growth</mark> &amp; churn',
      }),
    )
    expect(screen.queryByText('Plain summary')).toBeNull()
    expect(screen.getByText('Matched:')).toBeInTheDocument()
    expect(screen.getByText('growth').tagName).toBe('MARK')
  })

  it('reveals watch, copy link and open on hover without selecting the row', async () => {
    const { actions, item } = renderRow(makeRow({ url: 'https://artifacts.example.com/p/a1' }))
    const strip = item.querySelector('[data-revealed]') as HTMLElement
    expect(strip.dataset.revealed).toBe('false')
    fireEvent.mouseEnter(item)
    expect(strip.dataset.revealed).toBe('true')
    await userEvent.click(screen.getByRole('button', { name: /^Watch / }))
    await userEvent.click(screen.getByRole('button', { name: /^Copy link to / }))
    await userEvent.click(screen.getByRole('button', { name: /^Open / }))
    expect(actions.onWatch).toHaveBeenCalledTimes(1)
    expect(actions.onCopyLink).toHaveBeenCalledTimes(1)
    expect(actions.onOpen).toHaveBeenCalledTimes(1)
    expect(actions.onSelect).not.toHaveBeenCalled()
  })

  it('offers no Open action for a row without a link', () => {
    renderRow(makeRow())
    expect(screen.queryByRole('button', { name: /^Open / })).toBeNull()
    expect(screen.getByRole('button', { name: /^Watch / })).toBeInTheDocument()
  })

  it('labels the watch action Unwatch when already watching', () => {
    renderRow(makeRow({ i_watch: true }))
    expect(screen.getByRole('button', { name: /^Unwatch / })).toBeInTheDocument()
  })

  it('reveals the actions on keyboard focus and selects with Enter on the title', async () => {
    const { actions, item } = renderRow(makeRow())
    const strip = item.querySelector('[data-revealed]') as HTMLElement
    await userEvent.tab()
    expect(screen.getByRole('button', { name: 'Quarterly revenue review' })).toHaveFocus()
    expect(strip.dataset.revealed).toBe('true')
    await userEvent.keyboard('{Enter}')
    expect(actions.onSelect).toHaveBeenCalledTimes(1)
    expect(actions.onSelect).toHaveBeenCalledWith('a1')
  })

  it('hides Owner and Access and the hover actions in compact columns', () => {
    const { item } = renderRow(makeRow(), { columns: 'compact' })
    expect(within(item).queryByText('Pavel Dolezal')).toBeNull()
    expect(within(item).queryByText('Everyone')).toBeNull()
    expect(item.querySelector('[data-revealed]')).toBeNull()
    expect(within(item).getByText('just now')).toBeInTheDocument()
  })

  it('opens on double click and selects on single click', async () => {
    const { actions, item } = renderRow(makeRow())
    await userEvent.click(item)
    expect(actions.onSelect).toHaveBeenCalledWith('a1')
    fireEvent.doubleClick(item)
    expect(actions.onOpen).toHaveBeenCalledTimes(1)
  })

  it('marks the selected row', () => {
    const { item } = renderRow(makeRow(), { selected: true })
    expect(item).toHaveAttribute('aria-current', 'true')
  })
})

describe('ListHeader', () => {
  it('lists four columns in full mode', () => {
    render(<ListHeader columns="full" />)
    for (const label of ['Name', 'Owner', 'Access', 'Edited']) {
      expect(screen.getByText(label)).toBeInTheDocument()
    }
  })

  it('lists only Name and Edited in compact mode', () => {
    render(<ListHeader columns="compact" />)
    expect(screen.getByText('Name')).toBeInTheDocument()
    expect(screen.getByText('Edited')).toBeInTheDocument()
    expect(screen.queryByText('Owner')).toBeNull()
    expect(screen.queryByText('Access')).toBeNull()
  })
})
