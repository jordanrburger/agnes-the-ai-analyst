import { TooltipProvider } from '@keboola/design'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { DisplayMenu } from './DisplayMenu'

const FIELDS = [
  { key: 'status', label: 'Status' },
  { key: 'tags', label: 'Tags' },
]

describe('DisplayMenu', () => {
  it('renders only the sections it is given', async () => {
    render(
      <DisplayMenu
        ordering={{ items: [{ value: 'a', label: 'A' }], value: 'a', onChange: vi.fn() }}
      />,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Display' }))
    expect(await screen.findByText('Ordering')).toBeVisible()
    expect(screen.queryByText('Layout')).not.toBeInTheDocument()
    expect(screen.queryByText('Grouping')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Reset to default' })).not.toBeInTheDocument()
  })

  it('names the dialog it opens', async () => {
    render(<DisplayMenu layout={{ value: 'list', onChange: vi.fn() }} />)
    await userEvent.click(screen.getByRole('button', { name: 'Display' }))
    expect(await screen.findByRole('dialog')).toHaveAccessibleName()
  })

  it('switches layout', async () => {
    const onChange = vi.fn()
    render(<DisplayMenu layout={{ value: 'list', onChange }} />)
    await userEvent.click(screen.getByRole('button', { name: 'Display' }))
    await userEvent.click(await screen.findByRole('radio', { name: 'Grid' }))
    expect(onChange).toHaveBeenCalledWith('grid')
  })

  it('reports the shown fields as the viewer ticks them', async () => {
    const onChange = vi.fn()
    render(
      <DisplayMenu
        fields={{ label: 'Show on each artifact', items: FIELDS, shown: ['status'], onChange }}
      />,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Display' }))
    await userEvent.click(await screen.findByRole('checkbox', { name: 'Tags' }))
    await userEvent.click(screen.getByRole('checkbox', { name: 'Status' }))
    expect(onChange.mock.calls).toEqual([[['status', 'tags']], [[]]])
  })

  it('marks the button when changed and resets on request', async () => {
    const onReset = vi.fn()
    render(<DisplayMenu layout={{ value: 'grid', onChange: vi.fn() }} changed onReset={onReset} />)
    await userEvent.click(screen.getByRole('button', { name: /Display/ }))
    expect(screen.getByText('(changed)')).toBeInTheDocument()
    await userEvent.click(await screen.findByRole('button', { name: 'Reset to default' }))
    expect(onReset).toHaveBeenCalledOnce()
  })

  it('says what is applied on the button and draws its sections above the built-in rows', async () => {
    render(
      <DisplayMenu
        summary="My unit · Groups"
        sections={[{ key: 'who', label: 'Who', content: <span>Whole company</span> }]}
        grouping={{
          label: 'Levels shown',
          items: [{ value: '3', label: '3 levels' }],
          value: '3',
          onChange: vi.fn(),
        }}
      />,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Display · My unit · Groups' }))
    const who = await screen.findByRole('group', { name: 'Who' })
    expect(who).toHaveTextContent('Whole company')
    const levels = screen.getByText('Levels shown')
    expect(who.compareDocumentPosition(levels) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('names the icon-only button, with the changed state', () => {
    render(
      <TooltipProvider>
        <DisplayMenu compact changed />
      </TooltipProvider>,
    )
    expect(screen.getByRole('button', { name: 'Display (changed)' })).toBeInTheDocument()
  })
})
