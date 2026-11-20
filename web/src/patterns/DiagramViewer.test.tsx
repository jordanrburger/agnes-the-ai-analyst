import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { DiagramFigure, diagramViewerAction } from './ProseBlocks'

vi.mock('./diagramFullScreen', () => ({ diagramFullScreenOn: () => true }))

const SVG =
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 2000 300" width="100%" style="max-width: 2000px" onload="window.pwned = 1"><script>window.pwned = 1</script><rect width="2000" height="300"/><text x="10" y="20">Order placed</text></svg>'

describe('DiagramViewer', () => {
  it('opens the diagram full screen at its natural size, with zoom controls', async () => {
    const user = userEvent.setup()
    render(<>{diagramViewerAction(SVG)}</>)
    await user.click(screen.getByRole('button', { name: 'Open full screen' }))
    const dialog = screen.getByRole('dialog', { name: 'Diagram' })
    const svg = within(dialog).getByRole('group', { name: 'Diagram' }).querySelector('svg')
    expect(svg).toHaveAttribute('width', '2000')
    expect(svg).toHaveAttribute('height', '300')
    expect(svg?.querySelector('script')).toBeNull()
    expect(svg).not.toHaveAttribute('onload')
    expect(within(dialog).getByText('Order placed')).toBeInTheDocument()
    expect(within(dialog).getByText('100%')).toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Zoom in' }))
    expect(within(dialog).getByText('125%')).toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Zoom out' }))
    expect(within(dialog).getByText('100%')).toBeInTheDocument()
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('opens a guide page diagram in the same viewer', async () => {
    const user = userEvent.setup()
    render(<DiagramFigure title="Request flow" source={'flowchart LR\n  A[Client] --> B[API]'} />)
    const ready = () => screen.getByRole('button', { name: 'Open full screen' })
    await waitFor(() => expect(ready()).not.toHaveAttribute('aria-disabled', 'true'), {
      timeout: 10000,
    })
    await user.click(ready())
    const dialog = screen.getByRole('dialog', { name: 'Request flow' })
    expect(within(dialog).getByRole('button', { name: 'Fit to view' })).toBeInTheDocument()
    expect(within(dialog).getByText('API')).toBeInTheDocument()
  })
})
