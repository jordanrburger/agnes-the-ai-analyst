import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ARTIFACT, CLEAR, NOTICE, NOTICE_ACTION, NOTICE_RETIRE } from './events'
import { TranscriptItemsIsland } from './TranscriptItemsIsland'

let mount: HTMLElement
let slot: HTMLElement
let actions: unknown[]
const onAction = (e: Event) => actions.push((e as CustomEvent).detail)

function fire(type: string, detail?: unknown) {
  act(() => {
    document.dispatchEvent(new CustomEvent(type, { detail }))
  })
}

const DECK = {
  id: 'art-1',
  version: 1,
  url: 'https://hub.example.com/p/S1',
  title: 'Opening talk',
  created: true,
  visibility: 'instance',
  audience: 'shared',
}

beforeEach(() => {
  mount = document.createElement('div')
  slot = document.createElement('div')
  document.body.append(mount, slot)
  actions = []
  document.addEventListener(NOTICE_ACTION, onAction)
})

afterEach(() => {
  document.removeEventListener(NOTICE_ACTION, onAction)
  mount.remove()
  slot.remove()
  vi.restoreAllMocks()
})

describe('TranscriptItemsIsland', () => {
  it('shows a notice in plain words with the technical text behind a disclosure', () => {
    render(<TranscriptItemsIsland mount={mount} />)
    fire(NOTICE, {
      id: 'n-1',
      slot,
      text: 'The AI model is busy right now.',
      tone: 'warn',
      detail: 'engine_error: 529',
    })
    expect(slot.textContent).toContain('The AI model is busy right now.')
    expect(screen.getByText('engine_error: 529')).toBeTruthy()
  })

  it('shows an error notice as an error', () => {
    render(<TranscriptItemsIsland mount={mount} />)
    fire(NOTICE, { id: 'n-e', slot, text: 'Something went wrong.', tone: 'error' })
    expect(slot.querySelector('.note--danger')).toBeTruthy()
  })

  it('offers the notice action once and withdraws it when retired', async () => {
    const user = userEvent.setup()
    render(<TranscriptItemsIsland mount={mount} />)
    fire(NOTICE, {
      id: 'n-2',
      slot,
      text: 'No answer provided.',
      tone: 'warn',
      actionLabel: 'Continue',
    })
    await user.click(screen.getByRole('button', { name: 'Continue' }))
    expect(actions).toEqual([{ id: 'n-2' }])
    fire(NOTICE_RETIRE, { id: 'n-2' })
    expect(screen.queryByRole('button', { name: 'Continue' })).toBeNull()
  })

  it('moves a new artifact to the trash on Undo and brings it back on Restore', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(async (_url, init) => {
      return new Response(null, { status: init?.method === 'DELETE' ? 204 : 200 })
    })
    const user = userEvent.setup()
    render(<TranscriptItemsIsland mount={mount} />)
    fire(ARTIFACT, { id: 'a-1', slot, artifact: DECK, undoable: true })
    await user.click(screen.getByRole('button', { name: 'Undo' }))
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/artifacts/art-1',
      expect.objectContaining({ method: 'DELETE' }),
    )
    expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull()
    await user.click(screen.getByRole('button', { name: 'Restore' }))
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/artifacts/art-1/restore',
      expect.objectContaining({ method: 'POST' }),
    )
    expect(screen.getByRole('button', { name: 'Undo' })).toBeTruthy()
  })

  it('refuses an artifact whose link is not a reader link', () => {
    render(<TranscriptItemsIsland mount={mount} />)
    fire(ARTIFACT, {
      id: 'a-2',
      slot,
      artifact: { ...DECK, url: 'https://evil.example.com/x' },
      undoable: true,
    })
    expect(slot.textContent).toBe('')
  })

  it('forgets everything when the conversation changes', () => {
    render(<TranscriptItemsIsland mount={mount} />)
    fire(NOTICE, { id: 'n-3', slot, text: 'Turn cancelled.', tone: 'warn' })
    fire(CLEAR)
    expect(slot.textContent).toBe('')
  })
})
