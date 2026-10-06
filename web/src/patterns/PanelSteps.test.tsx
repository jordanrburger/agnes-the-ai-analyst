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

  it('has no current step once every step is complete', () => {
    const { container } = render(
      <PanelSteps label="Setup progress" steps={STEPS} current={STEPS.length} />,
    )
    expect(container.querySelector('[aria-current="step"]')).toBeNull()
  })

  it('renders static steps, never buttons', () => {
    render(<PanelSteps label="Setup progress" steps={STEPS} current={0} />)
    expect(screen.queryByRole('button')).toBeNull()
  })
})
