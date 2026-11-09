import { act, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Published } from './api'
import {
  identityChanged,
  carryPanel,
  documentKey,
  effectivePanel,
  discardBody,
  isAlreadyPublished,
  readableReason,
  receiptForOpenCopy,
  leaveAfterSave,
  startHandoff,
  resetPanels,
  readPanel,
  usePanelPreference,
  writePanel,
} from './documentPages'

function Probe({ id }: { id: string }) {
  const preference = usePanelPreference(id)
  const panel = effectivePanel(preference, true)
  return <p>{`${panel.open ? 'open' : 'closed'}:${panel.tab}`}</p>
}

beforeEach(() => resetPanels())

describe('the editor side panel across pages of one document', () => {
  it('stays closed on the chosen tab after the editor is rebuilt for another page', () => {
    const first = render(<Probe id="root1" />)
    expect(screen.getByText('open:pages')).toBeTruthy()
    act(() => writePanel('root1', { open: false, tab: 'comments' }))
    first.unmount()
    render(<Probe id="root1" />)
    expect(screen.getByText('closed:comments')).toBeTruthy()
  })

  it('keeps the choice when the document id becomes the artifact id after first publish', () => {
    act(() => writePanel('root1', { open: true, tab: 'assistant' }))
    act(() => carryPanel('root1', 'art1'))
    render(<Probe id="art1" />)
    expect(screen.getByText('open:assistant')).toBeTruthy()
    render(<Probe id="root1" />)
    expect(screen.getAllByText('open:assistant')).toHaveLength(2)
  })

  it('opens on Pages by default only when pages exist and nothing was chosen', () => {
    expect(effectivePanel(undefined, true)).toEqual({ open: true, tab: 'pages' })
    expect(effectivePanel(undefined, false)).toEqual({ open: false, tab: 'comments' })
    expect(effectivePanel({ open: false, tab: 'pages' }, true)).toEqual({
      open: false,
      tab: 'pages',
    })
  })

  it('is keyed by the root for a draft page and by the artifact once published', () => {
    expect(documentKey({ id: 'c1', parent_working_copy_id: 'root1' }, null)).toBe('root1')
    expect(documentKey({ id: 'root1', parent_working_copy_id: null }, null)).toBe('root1')
    expect(documentKey({ id: 'c1', parent_working_copy_id: 'root1' }, 'art1')).toBe('art1')
  })
})

describe('applying a publish result to the open copy', () => {
  const result = {
    artifact_id: 'art1',
    version: 1,
    pinned: false,
    status: 'complete',
    home: { artifact_id: 'art1', version: 1, pinned: false },
    pages: [
      {
        working_copy_id: 'c1',
        outcome: 'published',
        unpublished_changes: false,
        receipt: { artifact_id: 'art1', page_id: 'ap_1', version: 1, pinned: false },
      },
    ],
  } as Published

  it('never uses the home receipt as the base of a draft page', () => {
    expect(receiptForOpenCopy({ id: 'c1', parent_working_copy_id: 'root1' }, result)).toEqual({
      kind: 'reload',
    })
  })

  it('applies the home receipt to the document itself', () => {
    expect(receiptForOpenCopy({ id: 'root1', parent_working_copy_id: null }, result)).toEqual({
      kind: 'apply',
      artifactId: 'art1',
      version: 1,
    })
  })

  it('keeps publishing available when the home is published but pages are pending', () => {
    const target = { revision: 3, publishedRevision: 3 }
    expect(isAlreadyPublished({ ...target, pendingPages: 0 })).toBe(true)
    expect(isAlreadyPublished({ ...target, pendingPages: 2 })).toBe(false)
  })
})

describe('wording', () => {
  it('turns internal codes into sentences and keeps server sentences', () => {
    const mapped = readableReason({ code: 'invalid_content', message: 'invalid_content' })
    expect(mapped).not.toBe('invalid_content')
    expect(mapped).toMatch(/\s/)
    expect(readableReason({ code: 'other', message: 'The title is empty.' })).toBe(
      'The title is empty.',
    )
  })

  it('counts draft pages the same way wherever it names them', () => {
    expect(discardBody(1)).toMatch(/\b1\b/)
    expect(discardBody(3)).toMatch(/\b3\b/)
    expect(discardBody(3)).not.toBe(discardBody(0))
    expect(discardBody(0)).toBe(
      'Your unpublished text is deleted. Published versions are not affected.',
    )
  })
})

describe('leaving for the server copy after a publish', () => {
  it('leaves only when the flush saved', async () => {
    const leave = vi.fn()
    expect(await leaveAfterSave(async () => 'offline', leave)).toBe('unsaved')
    expect(await leaveAfterSave(async () => 'conflict', leave)).toBe('unsaved')
    expect(await leaveAfterSave(async () => 'failed', leave)).toBe('unsaved')
    expect(leave).not.toHaveBeenCalled()
    expect(await leaveAfterSave(async () => 'saved', leave)).toBe('left')
    expect(leave).toHaveBeenCalledTimes(1)
  })

  it('notices a changed identity and ignores an unchanged one', () => {
    const draftPage = { parent_working_copy_id: 'root1', artifact_id: null, page_id: null }
    expect(
      identityChanged(draftPage, {
        parent_working_copy_id: null,
        artifact_id: 'a1',
        page_id: 'p1',
      }),
    ).toBe(true)
    expect(identityChanged(draftPage, { ...draftPage })).toBe(false)
    expect(
      identityChanged(
        { parent_working_copy_id: null, artifact_id: null, page_id: null },
        { parent_working_copy_id: null, artifact_id: 'a1', page_id: null },
      ),
    ).toBe(true)
  })
})

describe('the handoff to the server copy', () => {
  it('navigates at once and reports when the page is still here after the wait', () => {
    vi.useFakeTimers()
    const go = vi.fn()
    const stuck = vi.fn()
    startHandoff(go, stuck, 10_000)
    expect(go).toHaveBeenCalledTimes(1)
    vi.advanceTimersByTime(9_999)
    expect(stuck).not.toHaveBeenCalled()
    vi.advanceTimersByTime(1)
    expect(stuck).toHaveBeenCalledTimes(1)
    vi.useRealTimers()
  })

  it('stops waiting when cancelled', () => {
    vi.useFakeTimers()
    const stuck = vi.fn()
    startHandoff(vi.fn(), stuck, 10_000)()
    vi.advanceTimersByTime(20_000)
    expect(stuck).not.toHaveBeenCalled()
    vi.useRealTimers()
  })
})

describe('the panel preference across a hard navigation', () => {
  it('is read back by a fresh module instance, with the carried artifact alias', async () => {
    writePanel('root1', { open: false, tab: 'comments' })
    carryPanel('root1', 'art1')
    vi.resetModules()
    const fresh = await import('./documentPages')
    expect(fresh.readPanel('art1')).toEqual({ open: false, tab: 'comments' })
    expect(fresh.readPanel('root1')).toEqual({ open: false, tab: 'comments' })
  })

  it('falls back to memory when storage throws', async () => {
    const spy = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('full')
    })
    writePanel('rootX', { open: true, tab: 'pages' })
    expect(readPanel('rootX')).toEqual({ open: true, tab: 'pages' })
    spy.mockRestore()
  })
})
