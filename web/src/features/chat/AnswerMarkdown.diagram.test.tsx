import { TooltipProvider } from '@keboola/design'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { diagramViewerHost } from '../../patterns/ProseBlocks'
import { AnswerMarkdown } from './AnswerMarkdown'

vi.mock('../../patterns/diagramFullScreen', () => ({ diagramFullScreenOn: () => true }))

describe('AnswerMarkdown with diagrams opening full screen', () => {
  it('offers Open full screen in a diagram toolbar instead of its own toggle', async () => {
    const { container } = render(
      <AnswerMarkdown
        text={'```mermaid\nflowchart LR\n  A[Order] --> B[Done]\n```'}
        streaming={false}
      />,
    )
    await waitFor(
      () => expect(screen.getByRole('button', { name: 'Open full screen' })).toBeTruthy(),
      {
        timeout: 10000,
      },
    )
    expect(
      container.querySelector(`.${diagramViewerHost} [aria-label='Fullscreen']`),
    ).not.toBeNull()
  })

  it('opens a diagram inside a view text block in the full-screen viewer', async () => {
    const user = userEvent.setup()
    const view = JSON.stringify({
      blocks: [{ type: 'text', text: '```mermaid\nflowchart LR\n  A[Plan] --> B[Ship]\n```' }],
    })
    render(
      <TooltipProvider>
        <AnswerMarkdown text={`\`\`\`agnes-view\n${view}\n\`\`\``} streaming={false} />
      </TooltipProvider>,
    )
    const open = () => screen.getByRole('button', { name: 'Open full screen' })
    await waitFor(() => expect(open()).not.toHaveAttribute('aria-disabled', 'true'), {
      timeout: 10000,
    })
    await user.click(open())
    const dialog = screen.getByRole('dialog', { name: 'Diagram' })
    expect(within(dialog).getByText('Ship')).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Fit to view' })).toBeInTheDocument()
  })
})
