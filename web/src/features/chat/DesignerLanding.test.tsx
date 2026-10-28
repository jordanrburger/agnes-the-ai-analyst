import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { DesignerLanding } from './DesignerLanding'
import { designerStarters } from './designerStarters'
import { StarterList } from './StarterList'
import { starterAction } from './starters'

describe('the workflow designer landing', () => {
  it('shows the designer label and its three starters and no generic landing', async () => {
    const onPick = vi.fn()
    render(
      <DesignerLanding
        composer={<textarea aria-label="Message" />}
        starters={
          <StarterList
            row={designerStarters}
            loading={false}
            failure={null}
            disabled={false}
            onPick={onPick}
            onRetry={null}
          />
        }
      />,
    )
    expect(screen.getByRole('heading', { name: 'Workflow designer' })).toBeTruthy()
    expect(screen.getAllByRole('button')).toHaveLength(3)
    expect(screen.getByRole('button', { name: 'Explain what this workflow does' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Is it ready to activate?' })).toBeTruthy()
    expect(screen.queryByText(/Good (morning|afternoon|evening)/)).toBeNull()
    expect(screen.queryByText(/Skills/)).toBeNull()
    expect(screen.queryByRole('combobox')).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: /Add a step after/ }))
    expect(onPick).toHaveBeenCalledWith(expect.objectContaining({ id: 'designer-add' }))
  })

  it('sends the first two starters and fills the composer for the third', () => {
    const [explain, ready, add] = designerStarters.starters.map(starterAction)
    expect(explain?.kind).toBe('send')
    expect(ready?.kind).toBe('send')
    expect(add).toMatchObject({ kind: 'fill', text: 'Add a step after the step called step name' })
    if (add?.kind === 'fill') {
      expect(add.text.slice(add.select[0], add.select[1])).toBe('step name')
    }
  })
})
