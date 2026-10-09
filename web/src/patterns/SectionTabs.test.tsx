import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { SectionTabs } from './SectionTabs'

const DATA = [
  { label: 'Sources', href: '/admin/data-sources', active: false, chain: true },
  { label: 'Tables', href: '/admin/tables', active: false, chain: true },
  { label: 'Data packages', href: '/admin/data-packages', active: true, chain: true },
  { label: 'Semantic sources', href: '/admin/semantic-sources', active: false },
]

describe('SectionTabs', () => {
  it('renders nothing without tabs, as _admin_tabs.html does', () => {
    const { container } = render(<SectionTabs items={[]} />)
    expect(container.innerHTML).toBe('')
  })

  it('draws the flow variant: arrows between chain members, a break before the rest', () => {
    const { container } = render(<SectionTabs items={DATA} />)
    const nav = container.querySelector('.admin-tabs > nav.tab-strip.tab-flow')!
    expect(nav.getAttribute('aria-label')).toBe('Section')
    expect(nav.querySelectorAll('.tab-flow__arrow')).toHaveLength(2)
    expect(nav.querySelectorAll('.tab-flow__break')).toHaveLength(1)
    const active = screen.getByRole('tab', { name: 'Data packages' })
    expect(active.className).toBe('tab-strip__item tab-flow__item is-active')
    expect(active.getAttribute('aria-selected')).toBe('true')
    expect(active.getAttribute('href')).toBe('/admin/data-packages')
  })

  it('draws the plain ds.tabs strip when no tab is a chain member', () => {
    const { container } = render(<SectionTabs items={DATA.map(({ chain: _c, ...t }) => t)} />)
    expect(container.querySelector('nav')!.className).toBe('tab-strip')
    expect(container.querySelector('.tab-flow__arrow')).toBeNull()
    expect(screen.getByRole('tab', { name: 'Tables' }).className).toBe('tab-strip__item')
  })

  it('hands a plain click to onSelect instead of loading the href', () => {
    const onSelect = vi.fn()
    render(<SectionTabs items={DATA} onSelect={onSelect} />)
    const tab = screen.getByRole('tab', { name: 'Tables' })
    expect(fireEvent.click(tab)).toBe(false)
    expect(onSelect).toHaveBeenCalledWith(DATA[1])
  })

  it('leaves a modified click and the active tab to the browser', () => {
    const onSelect = vi.fn()
    render(<SectionTabs items={DATA} onSelect={onSelect} />)
    expect(fireEvent.click(screen.getByRole('tab', { name: 'Tables' }), { metaKey: true })).toBe(
      true,
    )
    fireEvent.click(screen.getByRole('tab', { name: 'Data packages' }))
    expect(onSelect).not.toHaveBeenCalled()
  })

  it('shows a count next to a tab label, and none at zero', () => {
    render(
      <SectionTabs
        items={[
          { label: 'Requests', href: '/r', active: true, count: 7 },
          { label: 'Empty', href: '/e', active: false, count: 0 },
        ]}
      />,
    )
    expect(screen.getByRole('tab', { name: 'Requests 7' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Empty' })).toBeInTheDocument()
  })
})
