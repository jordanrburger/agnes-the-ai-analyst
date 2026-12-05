import { act, render, screen } from '@testing-library/react'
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

  it('waits for an async check, finishes early on the alternative and shows the result', async () => {
    let resolve: (value: string | null) => void = () => {}
    const user = userEvent.setup()
    render(
      <PanelSteps
        open
        onOpenChange={() => {}}
        title="Connect"
        label="Connect steps"
        steps={[
          {
            label: 'Connect',
            body: <p>Token</p>,
            submitLabel: 'Connect & validate',
            busyLabel: 'Connecting…',
            validate: () => new Promise<string | null>((r) => (resolve = r)),
          },
          { label: 'Tables', body: <p>Pick tables</p>, alternative: { label: 'Register only' } },
          { label: 'Share', body: <p>Share</p> },
        ]}
        finishLabel="Share & finish"
        onFinish={() => {}}
        result={{ label: 'Done', body: <p>Source added.</p> }}
      />,
    )

    await user.click(screen.getByRole('button', { name: 'Connect & validate' }))
    expect(screen.getByRole('button', { name: /Connecting/ })).toHaveProperty('disabled', true)
    await act(async () => resolve('Token rejected.'))
    expect(screen.getByText('Token rejected.')).toBeTruthy()

    await user.click(screen.getByRole('button', { name: 'Connect & validate' }))
    await act(async () => resolve(null))
    await user.click(screen.getByRole('button', { name: 'Register only' }))
    expect(screen.getByText('Source added.')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Done' })).toBeTruthy()
  })

  it('finishes from the primary when the step says so', async () => {
    const user = userEvent.setup()
    render(
      <PanelSteps
        open
        onOpenChange={() => {}}
        title="Connect"
        label="Connect steps"
        steps={[
          { label: 'Connect', body: <p>Token</p>, submitLabel: 'Create only', finishes: true },
          { label: 'Share', body: <p>Share</p> },
        ]}
        finishLabel="Share & finish"
        onFinish={() => {}}
        result={{ label: 'Done', body: <p>Created.</p> }}
      />,
    )

    await user.click(screen.getByRole('button', { name: 'Create only' }))
    expect(screen.getByText('Created.')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Done' })).toBeTruthy()
  })
})

describe('PanelSteps holding', () => {
  it('hides Cancel and disables the primary while a step is holding', () => {
    render(
      <PanelSteps
        open
        onOpenChange={() => {}}
        title="Run"
        label="Run steps"
        steps={[{ label: 'Work', body: <p>Running</p>, holding: true }]}
        finishLabel="Done"
        onFinish={() => {}}
      />,
    )
    expect(screen.queryByRole('button', { name: 'Cancel' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Done' }).getAttribute('aria-disabled')).toBe('true')
  })
})
