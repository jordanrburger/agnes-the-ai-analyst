import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { FactStrip } from './FactStrip'

describe('FactStrip', () => {
  it('renders each fact as a label over its value', () => {
    render(<FactStrip label="At a glance" facts={[{ label: 'Rows', value: '4,820' }]} />)
    const list = screen.getByLabelText('At a glance')
    expect(within(list).getByText('Rows').tagName).toBe('DT')
    expect(within(list).getByText('4,820').closest('dd')).not.toBeNull()
  })

  it('makes a fact with a hint reachable by keyboard', () => {
    render(
      <FactStrip facts={[{ label: 'Owner', value: 'Jane Doe', hint: 'Revenue Operations' }]} />,
    )
    expect(screen.getByText('Jane Doe')).toHaveAttribute('tabindex', '0')
  })

  it('renders nothing without facts', () => {
    const { container } = render(<FactStrip facts={[]} />)
    expect(container).toBeEmptyDOMElement()
  })
})
