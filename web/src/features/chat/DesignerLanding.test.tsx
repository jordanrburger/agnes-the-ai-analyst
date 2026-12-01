import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { DesignerLanding } from './DesignerLanding'
import { designerStarters } from './designerStarters'
import { bypassesOnboarding, landingMode, threadHeaderTitle } from './landingMode'
import { StarterList } from './StarterList'
import { starterAction } from './starters'

describe('the workflow designer landing', () => {
  it('labels the region once and shows its four starters and no generic landing', async () => {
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
    expect(screen.getByRole('region', { name: 'Workflow designer' })).toBeTruthy()
    expect(screen.queryByRole('heading')).toBeNull()
    expect(screen.getAllByRole('button')).toHaveLength(4)
    expect(screen.getByRole('button', { name: 'What happened in a run?' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Explain what this workflow does' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Is it ready to activate?' })).toBeTruthy()
    expect(screen.queryByText(/Good (morning|afternoon|evening)/)).toBeNull()
    expect(screen.queryByText(/Skills/)).toBeNull()
    expect(screen.queryByRole('combobox')).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: /Add a step after/ }))
    expect(onPick).toHaveBeenCalledWith(expect.objectContaining({ id: 'designer-add' }))
  })

  it('sends the first three starters and fills the composer for the fourth', () => {
    const [explain, ready, run, add] = designerStarters.starters.map(starterAction)
    expect(explain?.kind).toBe('send')
    expect(ready?.kind).toBe('send')
    expect(run?.kind).toBe('send')
    expect(add).toMatchObject({ kind: 'fill', text: 'Add a step after the step called step name' })
    if (add?.kind === 'fill') {
      expect(add.text.slice(add.select[0], add.select[1])).toBe('step name')
    }
  })

  it('keeps the generic landing for a normal chat and hides it for an agent link', () => {
    const idle = { workflow: undefined, started: false }
    expect(landingMode({ ...idle, embeddedAgent: null })).toBe('generic')
    expect(landingMode({ ...idle, embeddedAgent: 'sales' })).toBe('none')
    expect(landingMode({ workflow: 'wf-1', embeddedAgent: null, started: false })).toBe('designer')
    expect(landingMode({ workflow: 'wf-1', embeddedAgent: null, started: true })).toBe('none')
  })

  it('does not repeat the designer label in the chat header', () => {
    const base = { chatId: 'c1', embeddedAgent: null, title: 'Untitled chat', agentLabel: 'Agnes' }
    expect(threadHeaderTitle({ ...base, workflow: 'wf-1' })).toBe('Untitled chat')
    expect(threadHeaderTitle({ ...base, workflow: undefined })).toBe('Untitled chat')
    expect(threadHeaderTitle({ ...base, workflow: undefined, chatId: null })).toBe('Agnes')
  })

  it('names an agent topic by its own title, not the agent', () => {
    const inPane = {
      workflow: undefined,
      chatId: 'chat_1',
      embeddedAgent: 'a1',
      agentLabel: 'Revenue analyst',
    }
    expect(threadHeaderTitle({ ...inPane, title: 'Q3 churn', topic: false })).toBe(
      'Revenue analyst',
    )
    expect(threadHeaderTitle({ ...inPane, title: 'Q3 churn', topic: true })).toBe('Q3 churn')
  })

  it('sends every designer message to the designer, never to Stack onboarding or the add command', () => {
    expect(bypassesOnboarding('wf-1')).toBe(true)
    expect(bypassesOnboarding(undefined)).toBe(false)
  })
})
