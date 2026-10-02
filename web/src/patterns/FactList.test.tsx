import { render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { FactList } from './FactList'

describe('FactList', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('pairs each label with its value in a description list', () => {
    render(
      <FactList
        facts={[
          { label: 'Source', value: 'keboola' },
          { label: 'Tables', value: 3 },
        ]}
      />,
    )
    const terms = screen.getAllByRole('term').map((t) => t.textContent)
    const definitions = screen.getAllByRole('definition').map((d) => d.textContent)
    expect(terms).toEqual(['Source', 'Tables'])
    expect(definitions).toEqual(['keboola', '3'])
  })

  it('renders rich values and marks a warning value with its id', () => {
    render(
      <FactList
        facts={[
          {
            label: 'Shared with',
            value: <strong>0 groups</strong>,
            tone: 'warn',
            id: 'fact-groups',
          },
        ]}
      />,
    )
    const value = screen.getByRole('definition')
    expect(value).toHaveAttribute('id', 'fact-groups')
    expect(value).toHaveAttribute('data-tone', 'warn')
    expect(within(value).getByText('0 groups').tagName).toBe('STRONG')
  })

  it('lays facts out in rows unless a grid is asked for', () => {
    const { rerender } = render(<FactList facts={[{ label: 'Owner', value: 'Ada' }]} />)
    expect(screen.getByRole('definition').closest('dl')).toHaveAttribute('data-layout', 'rows')
    rerender(<FactList layout="grid" facts={[{ label: 'Owner', value: 'Ada' }]} />)
    expect(screen.getByRole('definition').closest('dl')).toHaveAttribute('data-layout', 'grid')
  })

  it('leaves a plain value without a tone', () => {
    render(<FactList facts={[{ label: 'Owner', value: 'Ada' }]} />)
    expect(screen.getByRole('definition')).not.toHaveAttribute('data-tone')
  })

  it('keeps every row when two facts share a label', () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {})
    const { rerender } = render(
      <FactList
        facts={[
          { label: 'Status', value: 'Current' },
          { label: 'Status', value: 'Previous' },
        ]}
      />,
    )
    rerender(<FactList facts={[{ label: 'Status', value: 'Previous' }]} />)
    expect(screen.getAllByRole('definition').map((d) => d.textContent)).toEqual(['Previous'])
    expect(consoleError).not.toHaveBeenCalled()
  })

  it('keeps a fact value mounted when another fact is inserted before it', () => {
    const owner = { label: 'Owner', value: <input aria-label="owner" defaultValue="" /> }
    const { rerender } = render(<FactList facts={[owner]} />)
    const input = screen.getByLabelText('owner') as HTMLInputElement
    input.value = 'edited'
    rerender(<FactList facts={[{ label: 'Status', value: 'Current' }, owner]} />)
    expect(screen.getByLabelText('owner')).toBe(input)
    expect(input.value).toBe('edited')
  })
})
