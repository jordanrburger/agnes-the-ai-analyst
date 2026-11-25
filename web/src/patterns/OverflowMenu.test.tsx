import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { OverflowMenu } from './OverflowMenu'

async function open() {
  await userEvent.click(screen.getByRole('button', { name: 'More actions for Sales orders' }))
}

describe('OverflowMenu', () => {
  it('lists link items and action items behind the ⋯ button', async () => {
    const onSelect = vi.fn()
    render(
      <OverflowMenu
        label="More actions for Sales orders"
        items={[
          { label: 'Manage in Admin', href: '/admin/x' },
          { label: 'Copy link', onSelect },
        ]}
      />,
    )
    await open()
    expect((await screen.findByText('Manage in Admin')).closest('a')).toHaveAttribute(
      'href',
      '/admin/x',
    )
    await userEvent.click(screen.getByText('Copy link'))
    expect(onSelect).toHaveBeenCalled()
  })

  it('reads a group of choices as radio items, with the chosen one checked', async () => {
    const onSelect = vi.fn()
    render(
      <OverflowMenu
        label="More actions for Sales orders"
        items={[
          { label: '1×', heading: 'Speed', checked: true, onSelect: vi.fn() },
          { label: '1.5×', checked: false, onSelect },
        ]}
      />,
    )
    await open()
    expect(await screen.findByRole('menuitemradio', { name: '1×' })).toHaveAttribute(
      'aria-checked',
      'true',
    )
    await userEvent.click(screen.getByRole('menuitemradio', { name: '1.5×' }))
    expect(onSelect).toHaveBeenCalled()
  })

  it('renders nothing without items', () => {
    const { container } = render(<OverflowMenu label="More" items={[]} />)
    expect(container).toBeEmptyDOMElement()
  })

  it('lists danger items last, after a separator, and keeps disabled items inert', async () => {
    const onDelete = vi.fn()
    const onArchive = vi.fn()
    render(
      <OverflowMenu
        label="More actions for Sales orders"
        items={[
          { label: 'Delete', onSelect: onDelete, danger: true },
          { label: 'Manage in Admin', href: '/admin/x' },
          { label: 'Archive', onSelect: onArchive, disabled: true },
        ]}
      />,
    )
    await open()
    const items = await screen.findAllByRole('menuitem')
    expect(items.map((i) => i.textContent)).toEqual(['Manage in Admin', 'Archive', 'Delete'])
    expect(screen.getByRole('separator')).toBeInTheDocument()
    expect(items[2]).toHaveClass('pattern-menu__item--danger')
    await userEvent.click(items[1]!)
    expect(onArchive).not.toHaveBeenCalled()
  })

  it('groups items under headings and shows a line under each, or the reason it is off', async () => {
    render(
      <OverflowMenu
        label="More actions for Sales orders"
        items={[
          { label: 'Agent step', description: 'An agent works on a task.', heading: 'Agents' },
          { label: 'Decision', description: 'Runs steps by a condition.', heading: 'Flow' },
          {
            label: 'Repeat',
            description: 'Runs steps again.',
            disabled: true,
            disabledReason: 'Off here.',
          },
        ]}
      />,
    )
    await open()
    const flow = await screen.findByRole('group', { name: 'Flow' })
    expect(screen.getByRole('group', { name: 'Agents' })).toHaveTextContent(
      'Agent stepAn agent works on a task.',
    )
    expect(flow).toHaveTextContent('DecisionRuns steps by a condition.')
    expect(flow).toHaveTextContent('RepeatOff here.')
    expect(flow).not.toHaveTextContent('Runs steps again.')
    const repeat = screen.getByRole('menuitem', { name: 'Repeat' })
    expect(repeat).toHaveAccessibleDescription('Off here.')
    expect(repeat).not.toHaveAttribute('title')
    expect(screen.getByRole('menuitem', { name: 'Decision' })).toHaveAccessibleDescription(
      'Runs steps by a condition.',
    )
  })

  it('finds an action across a submenu’s groups, and Escape clears the search before it closes', async () => {
    const onSelect = vi.fn()
    const user = userEvent.setup()
    render(
      <OverflowMenu
        label="More actions for Sales orders"
        items={[
          {
            label: 'Action',
            find: 'Find an action',
            items: [
              {
                label: 'Jira',
                description: 'Create an issue',
                items: [{ label: 'Create a Jira issue', description: 'One issue', onSelect }],
              },
              {
                label: 'Email',
                description: 'Send an email',
                items: [{ label: 'Send an email', description: 'In a person’s name' }],
              },
            ],
          },
        ]}
      />,
    )
    await open()
    await user.keyboard('{ArrowDown}{ArrowRight}')
    const field = await screen.findByRole('searchbox', { name: 'Find an action' })
    expect(screen.getByRole('menuitem', { name: 'Jira' })).toBeInTheDocument()
    await user.keyboard('jira')
    expect(field).toHaveValue('jira')
    expect(field).toHaveFocus()
    expect(screen.queryByRole('menuitem', { name: 'Jira' })).toBeNull()
    expect(screen.getByRole('menuitem', { name: 'Create a Jira issue' })).toBeInTheDocument()
    expect(screen.getByText('Jira')).toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Send an email' })).toBeNull()
    await user.type(field, 'xyz')
    expect(screen.getByText('Nothing matches “jiraxyz”.')).toBeInTheDocument()
    await user.keyboard('{Escape}')
    expect(field).toHaveValue('')
    await waitFor(() => expect(field).toHaveFocus())
    expect(screen.getByRole('menuitem', { name: 'Email' })).toBeInTheDocument()
    await user.type(field, 'jira{Enter}')
    expect(onSelect).toHaveBeenCalled()
  })
})
