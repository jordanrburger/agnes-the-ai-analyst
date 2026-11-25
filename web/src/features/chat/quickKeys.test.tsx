import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { ApprovalDecisionView } from './ApprovalDecisionView'
import {
  approvalChoice,
  clarifyAction,
  planChoice,
  quickKey,
  startsOwnAnswer,
  type QuickKeyEvent,
} from './quickKeys'

const press = (key: string, code: string, extra: Partial<QuickKeyEvent> = {}): QuickKeyEvent => ({
  key,
  code,
  altKey: false,
  ctrlKey: false,
  metaKey: false,
  shiftKey: false,
  repeat: false,
  isComposing: false,
  target: null,
  ...extra,
})

describe('quick choice keys', () => {
  it('allows on 1, denies on 2 and on Esc, and ignores everything else', () => {
    expect(approvalChoice(quickKey(press('1', 'Digit1')))).toBe('allow')
    expect(approvalChoice(quickKey(press('2', 'Numpad2')))).toBe('deny')
    expect(approvalChoice(quickKey(press('Escape', 'Escape')))).toBe('deny')
    expect(approvalChoice(quickKey(press('3', 'Digit3')))).toBeNull()
    expect(approvalChoice(quickKey(press('Enter', 'Enter')))).toBeNull()
    expect(approvalChoice(quickKey(press('1', 'Digit1', { metaKey: true })))).toBeNull()
    expect(approvalChoice(quickKey(press('1', 'Digit1', { repeat: true })))).toBeNull()
  })

  it('puts asking for something else after deny when the card takes a change', () => {
    expect(approvalChoice(quickKey(press('3', 'Digit3')), false, true)).toBe('change')
    expect(approvalChoice(quickKey(press('2', 'Digit2')), false, true)).toBe('deny')
    expect(approvalChoice(quickKey(press('4', 'Digit4')), true, true)).toBe('change')
    expect(approvalChoice(quickKey(press('3', 'Digit3')), true, true)).toBe('deny')
  })

  it('denies a tool call with the change typed on its quick card', async () => {
    const onDecide = vi.fn()
    render(
      <ApprovalDecisionView
        card={{
          kind: 'approval',
          requestId: 'r1',
          tool: 'mcp__agnes-foundation__query',
          command: 'query sales_2024',
          plan: '',
          preview: undefined,
          decision: null,
          sending: false,
        }}
        brand="Agnes"
        quick
        onDecide={onDecide}
      />,
    )
    await userEvent.type(
      screen.getByRole('textbox', { name: 'Something else' }),
      'use the 2025 table instead{Enter}',
    )
    expect(onDecide).toHaveBeenCalledWith('deny', 'use the 2025 table instead')
  })

  it('offers 2 for this chat and moves deny to 3 when the card allows it', () => {
    expect(approvalChoice(quickKey(press('1', 'Digit1')), true)).toBe('allow')
    expect(approvalChoice(quickKey(press('2', 'Digit2')), true)).toBe('allow_session')
    expect(approvalChoice(quickKey(press('3', 'Digit3')), true)).toBe('deny')
    expect(approvalChoice(quickKey(press('Escape', 'Escape')), true)).toBe('deny')
    expect(approvalChoice(quickKey(press('4', 'Digit4')), true)).toBeNull()
  })

  it('leaves digits and Enter typed into a field alone but still reads Esc there', () => {
    const field = document.createElement('input')
    expect(quickKey(press('1', 'Digit1', { target: field }))).toBeNull()
    expect(quickKey(press('Enter', 'Enter', { target: field }))).toBeNull()
    expect(quickKey(press('Escape', 'Escape', { target: field }))).toEqual({
      kind: 'escape',
      fromField: true,
    })
  })

  it('starts a plan on 1, opens the change box on 2, cancels on 3 and on Esc', () => {
    expect(planChoice(quickKey(press('1', 'Digit1')))).toBe('start')
    expect(planChoice(quickKey(press('2', 'Digit2')))).toBe('change')
    expect(planChoice(quickKey(press('3', 'Digit3')))).toBe('cancel')
    expect(planChoice(quickKey(press('Escape', 'Escape')))).toBe('cancel')
    expect(planChoice(quickKey(press('4', 'Digit4')))).toBeNull()
    expect(planChoice(quickKey(press('Enter', 'Enter')))).toBeNull()
  })

  it('picks an option by its number, the next number or a letter opens the own answer, Esc skips', () => {
    expect(clarifyAction(quickKey(press('2', 'Digit2')), 3)).toEqual({ kind: 'pick', index: 1 })
    expect(clarifyAction(quickKey(press('4', 'Digit4')), 3)).toEqual({ kind: 'own' })
    expect(clarifyAction(quickKey(press('5', 'Digit5')), 3)).toBeNull()
    expect(clarifyAction(quickKey(press('Enter', 'Enter')), 3)).toEqual({ kind: 'next' })
    expect(clarifyAction(quickKey(press('Escape', 'Escape')), 3)).toEqual({ kind: 'skip' })
    const field = document.createElement('input')
    expect(clarifyAction(quickKey(press('Escape', 'Escape', { target: field })), 3)).toEqual({
      kind: 'back-to-card',
    })
    expect(startsOwnAnswer(press('n', 'KeyN'))).toBe(true)
    expect(startsOwnAnswer(press('1', 'Digit1'))).toBe(false)
    expect(startsOwnAnswer(press('n', 'KeyN', { metaKey: true }))).toBe(false)
    expect(startsOwnAnswer(press('n', 'KeyN', { target: field }))).toBe(false)
  })
})
