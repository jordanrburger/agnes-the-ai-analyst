import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it } from 'vitest'
import type { AppMenuSection } from '../features/app-menu/types'
import { RailAppMenu } from './RailAppMenu'

const page = (tab: string, label: string) => ({
  tab_id: tab,
  label,
  path: `/app/${tab}`,
  href: `/apps/view/finance?tab=${tab}`,
})

const financial: AppMenuSection = {
  app_slug: 'finance',
  app_name: 'Finance app',
  label: 'Financial',
  items: [page('income', 'Income statement'), page('cash', 'Cash flow')],
  covers: [],
  more: [page('signals', 'Signals')],
}

const at = (tab: string) => ({ pathname: '/apps/view/finance', searchStr: `?tab=${tab}` })

afterEach(() => {
  localStorage.clear()
})

describe('RailAppMenu', () => {
  it('lists the pages as text rows, marks the current one and offers the other pages', async () => {
    render(<RailAppMenu sections={[financial]} iconMode={false} {...at('cash')} />)
    const group = screen.getByRole('group', { name: 'Financial' })
    const current = within(group).getByRole('link', { name: 'Cash flow' })
    expect(current).toHaveAttribute('aria-current', 'page')
    expect(within(group).getByRole('link', { name: 'Income statement' })).not.toHaveAttribute(
      'aria-current',
    )
    await userEvent.click(within(group).getByRole('button', { name: 'More pages…' }))
    expect(await screen.findByRole('menuitem', { name: 'Signals' })).toBeInTheDocument()
  })

  it('keeps the current page visible when the section is folded', async () => {
    render(<RailAppMenu sections={[financial]} iconMode={false} {...at('cash')} />)
    await userEvent.click(screen.getByRole('button', { name: 'Financial' }))
    const group = screen.getByRole('group', { name: 'Financial' })
    expect(
      within(group)
        .getAllByRole('link')
        .map((link) => link.textContent),
    ).toEqual(['Cash flow'])
    expect(within(group).queryByRole('button', { name: 'More pages…' })).toBeNull()
  })

  it('shows a page from outside the section as the current row', () => {
    render(<RailAppMenu sections={[financial]} iconMode={false} {...at('signals')} />)
    const group = screen.getByRole('group', { name: 'Financial' })
    expect(within(group).getByRole('link', { name: 'Signals' })).toHaveAttribute(
      'aria-current',
      'page',
    )
  })

  it('leaves a pinned page to its pin instead of marking it twice', () => {
    render(
      <RailAppMenu
        sections={[financial]}
        iconMode={false}
        pinnedTabs={new Set(['finance\nsignals'])}
        {...at('signals')}
      />,
    )
    const group = screen.getByRole('group', { name: 'Financial' })
    expect(within(group).queryByRole('link', { name: 'Signals' })).toBeNull()
  })

  it('collapses to one button in the icon rail that lists the pages', async () => {
    render(<RailAppMenu sections={[financial]} iconMode {...at('cash')} />)
    expect(screen.queryByRole('link')).toBeNull()
    const button = screen.getByRole('button', { name: 'Financial pages' })
    expect(button).toHaveClass('on')
    expect(button).toHaveAttribute('aria-current', 'page')
    await userEvent.click(button)
    expect(await screen.findByRole('menuitem', { name: 'Cash flow' })).toHaveAttribute(
      'aria-current',
      'page',
    )
    expect(screen.getByRole('menuitem', { name: 'Income statement' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'More pages' })).toBeInTheDocument()
  })

  it('leaves the icon rail button unmarked on another app page', () => {
    render(<RailAppMenu sections={[financial]} iconMode pathname="/apps" searchStr="" />)
    expect(screen.getByRole('button', { name: 'Financial pages' })).not.toHaveClass('on')
  })
})
