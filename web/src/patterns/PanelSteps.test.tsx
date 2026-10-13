import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { PanelSteps } from './PanelSteps'

function Wizard({ onFinish }: { onFinish: () => void }) {
  const [name, setName] = useState('')
  return (
    <PanelSteps
      open
      onOpenChange={() => {}}
      title="Add"
      label="Add steps"
      steps={[
        {
          label: 'Name',
          body: <input aria-label="Name" value={name} onChange={(e) => setName(e.target.value)} />,
          validate: () => (name ? null : 'A name is required.'),
        },
        {
          label: 'Confirm',
          body: (
            <>
              <p>Add {name}?</p>
              <input aria-label="Note" />
            </>
          ),
        },
      ]}
      finishLabel="Add it"
      onFinish={onFinish}
    />
  )
}

describe('PanelSteps', () => {
  it('keeps a step open until it validates, then walks to the finish', async () => {
    const onFinish = vi.fn()
    const user = userEvent.setup()
    render(<Wizard onFinish={onFinish} />)

    await user.click(screen.getByRole('button', { name: 'Continue' }))
    expect(screen.getByText('A name is required.')).toBeTruthy()
    expect(screen.queryByText(/Add .*\?/)).toBeNull()

    await user.type(screen.getByLabelText('Name'), 'orders{Enter}')
    expect(screen.getByText('Add orders?')).toBeTruthy()

    await user.click(screen.getByRole('button', { name: 'Back' }))
    expect(screen.getByLabelText('Name')).toHaveProperty('value', 'orders')

    await user.click(screen.getByRole('button', { name: 'Continue' }))
    await user.type(screen.getByLabelText('Note'), 'x{Enter}')
    expect(onFinish).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: 'Add it' }))
    expect(onFinish).toHaveBeenCalledOnce()
  })
})
