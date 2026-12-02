import { describe, expect, it } from 'vitest'
import { acceptFrame, withTarget, type FrameContext } from './artifactSelection'

const ctx = (over: Partial<FrameContext> = {}): FrameContext => ({
  mode: 'region',
  staged: false,
  acting: true,
  now: 1000,
  ...over,
})

const region = {
  type: 'ask-region',
  capture_id: 'c1',
  rect: { x: 1, y: 2, width: 3, height: 4 },
  text: 'revenue',
}

describe('acceptFrame', () => {
  it('stages a region only after its capture was announced during a gesture', () => {
    const none = acceptFrame([], region, ctx())
    expect(none.selection).toBeNull()
    const announced = acceptFrame([], { type: 'ask-capture-start', id: 'c1' }, ctx())
    expect(announced.pending).toEqual([{ id: 'c1', at: 1000 }])
    const staged = acceptFrame(announced.pending, region, ctx({ now: 2000 }))
    expect(staged.selection).toMatchObject({ kind: 'region', text: 'revenue', queries_omitted: 0 })
    expect(staged.pending).toEqual([])
  })

  it('ignores an announcement the reader did not act on, and a result after the window', () => {
    expect(
      acceptFrame([], { type: 'ask-capture-start', id: 'c1' }, ctx({ acting: false })).pending,
    ).toEqual([])
    const late = acceptFrame([{ id: 'c1', at: 0 }], region, ctx({ now: 10_000 }))
    expect(late.selection).toBeNull()
  })

  it('gates every kind on the mode and never swaps a staged chip', () => {
    expect(
      acceptFrame([], { type: 'ask-select', exact: 'abc' }, ctx({ mode: 'pick' })).selection,
    ).toBeNull()
    expect(
      acceptFrame([], { type: 'ask-select', exact: 'abc' }, ctx({ mode: 'text', staged: true }))
        .selection,
    ).toBeNull()
    expect(
      acceptFrame([], { type: 'ask-select', exact: 'abc' }, ctx({ mode: 'text' })).selection,
    ).toEqual({
      exact: 'abc',
      prefix: '',
      suffix: '',
    })
  })

  it('drops a message over a cap instead of trimming it', () => {
    const long = { type: 'ask-select', exact: 'x'.repeat(2001) }
    expect(acceptFrame([], long, ctx({ mode: 'text' })).selection).toBeNull()
  })

  it('relays a picked cell binding only when it is valid and keeps the pick otherwise', () => {
    const binding = {
      selector: '#t > tbody > tr:nth-of-type(2) > td:nth-of-type(2)',
      query: 'revenue',
      result: 'r1',
      key_field: 'region',
      key: 42,
      field: 'amount',
      format: 'number',
      source: 'component',
      text: '1,200',
    }
    const pick = { type: 'ask-pick', capture_id: 'c1', text: '1,200', query: 'revenue', binding }
    const pending = [{ id: 'c1', at: 1000 }]
    expect(acceptFrame(pending, pick, ctx({ mode: 'pick' })).selection).toMatchObject({ binding })
    const other = { ...pick, binding: { ...binding, query: 'costs' } }
    const kept = acceptFrame(pending, other, ctx({ mode: 'pick' })).selection
    expect(kept).toMatchObject({ kind: 'pick', query: 'revenue' })
    expect(kept).not.toHaveProperty('binding')
    const nan = { ...pick, binding: { ...binding, key: Number.NaN } }
    expect(acceptFrame(pending, nan, ctx({ mode: 'pick' })).selection).not.toHaveProperty('binding')
  })

  it('carries the artifact and version it was taken from', () => {
    expect(withTarget({ exact: 'a' }, { ref: 'r', version: 3 })).toEqual({
      exact: 'a',
      target: { artifact: 'r', version: 3 },
    })
  })
})
