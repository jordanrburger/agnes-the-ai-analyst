import { act, renderHook } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { SelectionWire } from './contextSelection'
import { useComposerContext } from './useComposerContext'

const SELECTION: SelectionWire = {
  exact: 'grew 12 %',
  prefix: '',
  suffix: '',
  target: { artifact: 'shr_q3', version: 3 },
}

describe('composer context across the gap resolver', () => {
  it('holds a selection until the resubmitted question takes it', () => {
    const { result } = renderHook(() => useComposerContext())
    act(() => result.current.setSelection(SELECTION))
    expect(result.current.selection).toEqual(SELECTION)

    let taken: ReturnType<typeof result.current.take> | undefined
    act(() => {
      taken = result.current.take(true)
    })
    expect(taken?.selection).toEqual(SELECTION)
    expect(result.current.selection).toBeNull()
  })

  it('keeps the selection when the message has no text to ask about it', () => {
    const { result } = renderHook(() => useComposerContext())
    act(() => result.current.setSelection(SELECTION))
    let taken: ReturnType<typeof result.current.take> | undefined
    act(() => {
      taken = result.current.take(false)
    })
    expect(taken?.selection).toBeNull()
    expect(result.current.selection).toEqual(SELECTION)
  })

  it('carries a run reference with the question and clears it', () => {
    const { result } = renderHook(() => useComposerContext())
    act(() => result.current.setRun({ runId: 'run_1', headline: 'Up 4%' }))
    let taken: ReturnType<typeof result.current.take> | undefined
    act(() => {
      taken = result.current.take(true)
    })
    expect(taken?.run).toEqual({ runId: 'run_1', headline: 'Up 4%' })
    expect(result.current.run).toBeNull()
  })

  it('puts a refused send back without overwriting a newer selection', () => {
    const { result } = renderHook(() => useComposerContext())
    act(() => result.current.setSelection(SELECTION))
    let taken: ReturnType<typeof result.current.take> | undefined
    act(() => {
      taken = result.current.take(true)
    })
    act(() => result.current.restore(taken ?? { selection: null, run: null, about: null }))
    expect(result.current.selection).toEqual(SELECTION)

    const newer: SelectionWire = { ...SELECTION, exact: 'fell 3 %' }
    act(() => result.current.setSelection(newer))
    act(() => result.current.restore(taken ?? { selection: null, run: null, about: null }))
    expect(result.current.selection).toEqual(newer)
  })
})
