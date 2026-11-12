import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { AccessCell } from './AccessCell'

describe('AccessCell', () => {
  it('shows the label without a button when the viewer cannot change it', () => {
    render(<AccessCell level="private" label="Private" />)
    expect(screen.getByText('Private')).toBeInTheDocument()
    expect(screen.queryByRole('button')).toBeNull()
  })

  it('opens the share action from a quiet button', async () => {
    const onChange = vi.fn()
    render(<AccessCell level="groups" label="Groups" actionLabel="Share it" onChange={onChange} />)
    await userEvent.click(screen.getByRole('button', { name: 'Share it' }))
    expect(onChange).toHaveBeenCalledOnce()
  })

  it('lists menu actions behind the same button', async () => {
    const onSelect = vi.fn()
    render(
      <AccessCell
        level="groups"
        label="Shared"
        actionLabel="Actions"
        menu={[{ label: 'Make private', onSelect }]}
      />,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Actions' }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Make private' }))
    expect(onSelect).toHaveBeenCalledOnce()
  })

  it('draws a public link in the warning colour and a detail line under the label', () => {
    render(<AccessCell level="public" label="Public link" detail="Anyone with the link." />)
    expect(screen.getByText('Public link').getAttribute('data-level')).toBe('public')
    expect(screen.getByText('Anyone with the link.')).toBeInTheDocument()
  })

  it('stays plain text at the inline size even when it could be changed', () => {
    render(
      <AccessCell
        level="groups"
        label="Finance"
        size="inline"
        actionLabel="Share"
        onChange={vi.fn()}
      />,
    )
    expect(screen.getByText('Finance').getAttribute('data-size')).toBe('inline')
    expect(screen.queryByRole('button')).toBeNull()
  })
})
