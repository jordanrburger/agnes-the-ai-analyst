import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { PanelSteps } from './PanelSteps'

const STEPS = ['Connect', 'Choose tools', 'Who can use it', 'Done'] as const

describe('PanelSteps', () => {
  it('renders a labelled, ordered list with one numbered entry per step', () => {
    render(<PanelSteps label="Setup progress" steps={STEPS} current={1} />)
    const list = screen.getByRole('list', { name: 'Setup progress' })
    const items = within(list).getAllByRole('listitem')
    expect(items).toHaveLength(4)
    expect(items.map((item) => item.textContent)).toEqual([
      expect.stringContaining('Connect'),
      expect.stringContaining('Choose tools'),
      expect.stringContaining('Who can use it'),
      expect.stringContaining('Done'),
    ])
  })

  it('marks only the current step as the current one', () => {
    const { container } = render(<PanelSteps label="Setup progress" steps={STEPS} current={2} />)
    const current = container.querySelectorAll('[aria-current="step"]')
    expect(current).toHaveLength(1)
    expect(current[0]).toHaveTextContent('Who can use it')
  })

  it('keeps the final step current on the last screen', () => {
    const { container } = render(
      <PanelSteps label="Setup progress" steps={STEPS} current={STEPS.length - 1} />,
    )
    const current = container.querySelectorAll('[aria-current="step"]')
    expect(current).toHaveLength(1)
    expect(current[0]).toHaveTextContent('Done')
  })

  it('leaves a skipped step unmarked rather than complete', () => {
    const { container } = render(
      <PanelSteps label="Setup progress" steps={STEPS} current={3} skipped={[1, 2]} />,
    )
    expect(
      Array.from(container.querySelectorAll('[data-status]')).map((step) =>
        step.getAttribute('data-status'),
      ),
    ).toEqual(['complete', 'upcoming', 'upcoming', 'active'])
  })

  it('renders static steps, never buttons', () => {
    render(<PanelSteps label="Setup progress" steps={STEPS} current={0} />)
    expect(screen.queryByRole('button')).toBeNull()
  })
})
