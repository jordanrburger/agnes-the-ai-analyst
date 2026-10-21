import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { ResourceName } from './ResourceName'

describe('ResourceName', () => {
  it('links the title and shows the second line', () => {
    render(<ResourceName kind="data" title="Sales pipeline" href="/p/sales" meta="Open deals" />)
    expect(screen.getByRole('link', { name: 'Sales pipeline' })).toHaveAttribute('href', '/p/sales')
    expect(screen.getByText('Open deals')).toBeInTheDocument()
  })

  it('toggles a folder from its chevron and reports whether it is open', () => {
    const onToggle = vi.fn()
    render(
      <ResourceName
        kind="folder"
        title="Q3 board pack"
        expand={{ open: false, onToggle, label: 'Show files in Q3 board pack' }}
      />,
    )
    const chevron = screen.getByRole('button', { name: 'Show files in Q3 board pack' })
    expect(chevron).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(chevron)
    expect(onToggle).toHaveBeenCalledOnce()
  })

  it('draws no chevron in a card', () => {
    render(
      <ResourceName
        variant="card"
        kind="folder"
        title="Q3 board pack"
        expand={{ open: false, onToggle: () => {}, label: 'Show files' }}
      />,
    )
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })

  it('puts the actions of a card in its title line', () => {
    render(
      <ResourceName
        variant="card"
        kind="skill"
        title="Quote checker"
        actions={<button>Pin</button>}
      />,
    )
    expect(
      screen.getByRole('button', { name: 'Pin' }).closest('.resource-name__line'),
    ).not.toBeNull()
  })

  it('draws no tile without a kind and puts chips ahead of the second line', () => {
    const { container } = render(
      <ResourceName
        title="Weekly KPI snapshot"
        href="/a/1"
        lead={<span>leadership</span>}
        meta="Revenue and churn"
        flags={<span>New</span>}
        linkProps={{ 'data-row-title': 'a1', title: 'Weekly KPI snapshot' }}
      />,
    )
    expect(container.querySelector('[data-kind-tile]')).toBeNull()
    const second = container.querySelector('.resource-name__second')
    expect(second?.firstElementChild).toHaveTextContent('leadership')
    expect(second?.lastElementChild).toHaveTextContent('Revenue and churn')
    expect(screen.getByRole('link')).toHaveAttribute('data-row-title', 'a1')
    expect(screen.getByText('New').closest('.resource-name__line')).not.toBeNull()
  })
})
