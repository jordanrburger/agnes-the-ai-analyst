import { TooltipProvider } from '@keboola/design'
import { render, screen, waitFor } from '@testing-library/react'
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

  it('offers Open full screen for a diagram inside a view text block', async () => {
    const view = JSON.stringify({
      blocks: [{ type: 'text', text: '```mermaid\nflowchart LR\n  A[Plan] --> B[Ship]\n```' }],
    })
    render(
      <TooltipProvider>
        <AnswerMarkdown text={`\`\`\`agnes-view\n${view}\n\`\`\``} streaming={false} />
      </TooltipProvider>,
    )
    await waitFor(
      () => expect(screen.getByRole('button', { name: 'Open full screen' })).toBeTruthy(),
      { timeout: 10000 },
    )
  })
})
