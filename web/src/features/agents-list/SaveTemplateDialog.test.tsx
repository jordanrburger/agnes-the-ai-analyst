import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { nameClash, SaveTemplateDialog } from './SaveTemplateDialog'

describe('nameClash', () => {
  it('suggests the next free name when the name is taken', () => {
    expect(nameClash('Month-end close check', ['month-end close check'])).toBe(
      'Month-end close check 2',
    )
    expect(nameClash('Close', ['Close', 'Close 2'])).toBe('Close 3')
    expect(nameClash('Close', ['Other'])).toBeNull()
    expect(nameClash('  ', ['  '])).toBeNull()
  })
})

describe('SaveTemplateDialog', () => {
  it('warns about a name you can already see, without blocking the save', async () => {
    const onSave = vi.fn()
    render(
      <SaveTemplateDialog
        open
        agentName="Month-end close check"
        takenNames={['Month-end close check']}
        agentRole="Checks the close."
        editHref="/agents"
        busy={false}
        problem={null}
        onCancel={vi.fn()}
        onSave={onSave}
      />,
    )
    expect(screen.getByRole('status')).toHaveTextContent('like “Month-end close check 2”')
    await userEvent.click(screen.getByRole('button', { name: 'Save template' }))
    expect(onSave).toHaveBeenCalledWith({
      name: 'Month-end close check',
      description: 'Checks the close.',
    })
    await userEvent.type(screen.getByLabelText('Template name'), ' for EMEA')
    expect(screen.queryByRole('status')).toBeNull()
  })
})
