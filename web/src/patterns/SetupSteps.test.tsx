import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { SetupCopyChip, SetupLayout, SetupMockRows, SetupSteps } from './SetupSteps'

const steps = [
  { id: 'a', title: 'First', body: <p>One</p>, actions: <button type="button">Go</button> },
  { id: 'b', title: 'Second', body: <p>Two</p> },
]

describe('SetupSteps', () => {
  it('numbers the steps and gives them readable names', () => {
    render(<SetupSteps steps={steps} label="Set up" />)
    expect(screen.getByRole('list', { name: 'Set up' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: /Step 1:\s*First/ })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: /Step 2:\s*Second/ })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Go' })).toBeInTheDocument()
  })

  it('marks the first step that is not done as active', () => {
    const { container } = render(
      <SetupSteps
        steps={steps.map((s, i) => ({ ...s, status: i === 0 ? 'done' : 'todo' }))}
        label="x"
      />,
    )
    const items = container.querySelectorAll('.setup-steps__step')
    expect(items[0]).toHaveAttribute('data-status', 'done')
    expect(items[1]).toHaveAttribute('data-status', 'active')
  })

  it('keeps every marker neutral without any status', () => {
    const { container } = render(<SetupSteps steps={steps} label="x" />)
    const items = container.querySelectorAll('.setup-steps__step')
    expect(items[0]).toHaveAttribute('data-status', 'todo')
    expect(items[1]).toHaveAttribute('data-status', 'todo')
  })
})

describe('SetupCopyChip', () => {
  it('shows the value and copies it on click', async () => {
    let copied = ''
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText: (text: string) => ((copied = text), Promise.resolve()) },
    })
    render(<SetupCopyChip label="the question" value="Ask me" />)
    await userEvent.click(screen.getByRole('button', { name: 'Copy the question' }))
    expect(copied).toBe('Ask me')
  })
})

describe('SetupLayout', () => {
  it('renders the aside only when given', () => {
    const { rerender } = render(<SetupLayout main={<p>Main</p>} />)
    expect(screen.queryByRole('complementary')).not.toBeInTheDocument()
    rerender(<SetupLayout main={<p>Main</p>} aside={<p>Side</p>} />)
    expect(screen.getByRole('complementary')).toBeInTheDocument()
  })
})

describe('SetupMockRows', () => {
  it('shows the action on the highlighted row only', () => {
    render(
      <SetupMockRows
        action="Connect"
        rows={[
          { id: 'a', icon: null, label: 'A', status: 'Connected' },
          { id: 'b', icon: null, label: 'B', status: 'Custom', highlight: true },
        ]}
      />,
    )
    expect(screen.getAllByText('Connect')).toHaveLength(1)
  })
})
