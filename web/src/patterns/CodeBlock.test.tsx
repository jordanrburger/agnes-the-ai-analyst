import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { CodeBlock } from './CodeBlock'

afterEach(() => vi.restoreAllMocks())

describe('CodeBlock', () => {
  it('renders the code as a labelled region, not a tab stop when nothing scrolls', () => {
    render(<CodeBlock code="SELECT 1" label="SQL template" />)
    const pre = screen.getByRole('region', { name: 'SQL template' })
    expect(pre.tagName).toBe('PRE')
    expect(pre).not.toHaveAttribute('tabindex')
    expect(pre).toHaveTextContent('SELECT 1')
  })

  it('marks a block whose lines run past the right edge', () => {
    vi.spyOn(HTMLElement.prototype, 'scrollWidth', 'get').mockReturnValue(900)
    vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(300)
    const { container } = render(<CodeBlock code="SELECT a_very_long_line" label="SQL" />)
    expect(container.querySelector('.pattern-code')).toHaveAttribute('data-more-right', 'true')
    expect(screen.getByRole('region', { name: 'SQL' })).toHaveAttribute('tabindex', '0')
  })

  it('caps a long block and lets the reader show all of it', () => {
    vi.spyOn(HTMLElement.prototype, 'scrollHeight', 'get').mockReturnValue(1200)
    vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(480)
    const code = Array.from({ length: 60 }, (_, i) => `line ${i}`).join('\n')
    const { container } = render(<CodeBlock id="sql" code={code} label="SQL" />)
    expect(container.querySelector('.pattern-code')).toHaveAttribute('data-clamped', 'true')
    const toggle = screen.getByRole('button', { name: 'Show all 60 lines' })
    fireEvent.click(toggle)
    expect(screen.getByRole('region', { name: 'SQL' })).toHaveAttribute('data-expanded', 'true')
    expect(screen.getByRole('button', { name: 'Show less' })).toHaveAttribute(
      'aria-expanded',
      'true',
    )
  })

  it('collapses again when the code changes', () => {
    vi.spyOn(HTMLElement.prototype, 'scrollHeight', 'get').mockReturnValue(1200)
    vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(480)
    const { rerender } = render(<CodeBlock code={'a\nb'} label="SQL" />)
    fireEvent.click(screen.getByRole('button', { name: 'Show all 2 lines' }))
    rerender(<CodeBlock code={'c\nd\ne'} label="SQL" />)
    expect(screen.getByRole('region', { name: 'SQL' })).toHaveAttribute('data-expanded', 'false')
    expect(screen.getByRole('button', { name: 'Show all 3 lines' })).toHaveAttribute(
      'aria-controls',
      screen.getByRole('region', { name: 'SQL' }).id,
    )
  })

  it('shows which lines a version added and removed against the one it is compared to', () => {
    render(
      <CodeBlock
        label="SQL"
        compareTo={'SELECT *\nFROM t\nWHERE a = 1'}
        code={'SELECT *\nFROM t\nWHERE b = 2'}
      />,
    )
    const region = screen.getByRole('region', { name: 'SQL' })
    expect(region).toHaveTextContent('- WHERE a = 1 (removed)')
    expect(region).toHaveTextContent('+ WHERE b = 2 (added)')
    expect(region).toHaveTextContent('FROM t')
  })
})
