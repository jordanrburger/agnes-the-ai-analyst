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
