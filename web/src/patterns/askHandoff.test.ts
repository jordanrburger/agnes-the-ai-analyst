import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  ASK_HANDOFF_KEY,
  CHAT_TOOL_KEY,
  HANDOFF_MAX_AGE_MS,
  askInChat,
  peekHomeAsk,
  takeHomeAsk,
  takeHomeTool,
} from './askHandoff'
import { setAppNavigate } from '../clientLinks'
import { toast } from './toast'

const file = new File(['a,b\n1,2'], 'sales.csv', { type: 'text/csv' })

function failingIndexedDb() {
  return {
    open: () => {
      const request: { onerror?: () => void; error: Error } = { error: new Error('blocked') }
      queueMicrotask(() => request.onerror?.())
      return request
    },
  }
}

let assign: ReturnType<typeof vi.fn>

beforeEach(() => {
  assign = vi.fn()
  vi.stubGlobal('location', { ...window.location, assign })
  vi.stubGlobal('indexedDB', failingIndexedDb())
  vi.spyOn(toast, 'error').mockImplementation(() => () => {})
  sessionStorage.clear()
})

afterEach(() => {
  setAppNavigate(null)
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  sessionStorage.clear()
})

describe('askInChat', () => {
  it('still sends the question when the browser cannot hold the files', async () => {
    await expect(askInChat('Why did sales drop?', [file])).resolves.toBe(true)
    expect(toast.error).toHaveBeenCalled()
    expect(assign).toHaveBeenCalledWith('/chat')
    expect(JSON.parse(sessionStorage.getItem(ASK_HANDOFF_KEY) ?? '{}')).toMatchObject({
      text: 'Why did sales drop?',
      files: 0,
    })
  })

  it('falls back to the question in the address when session storage is unavailable', async () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('quota')
    })
    await expect(askInChat('Why did sales drop?', [file])).resolves.toBe(true)
    expect(assign).toHaveBeenCalledWith('/chat?q=Why%20did%20sales%20drop%3F')
  })

  it('opens the conversation Home already prepared and hands it the question', async () => {
    await expect(askInChat('Why?', [], undefined, false, 'chat_1')).resolves.toBe(true)
    expect(assign).toHaveBeenCalledWith('/chat?session=chat_1')
    expect(takeHomeAsk()?.session).toBe('chat_1')
  })

  it('moves to the chat inside the app instead of reloading the page', async () => {
    const navigate = vi.fn(() => true)
    setAppNavigate(navigate)
    await expect(askInChat('Why?', [], undefined, false, 'chat_1')).resolves.toBe(true)
    expect(navigate).toHaveBeenCalledWith('/chat?session=chat_1')
    expect(assign).not.toHaveBeenCalled()
  })

  it('reloads when it is already on the chat so the new chat reads the question', async () => {
    const navigate = vi.fn(() => true)
    setAppNavigate(navigate)
    vi.stubGlobal('location', { ...window.location, pathname: '/chat', assign })
    await expect(askInChat('Why?')).resolves.toBe(true)
    expect(navigate).not.toHaveBeenCalled()
    expect(assign).toHaveBeenCalledWith('/chat')
  })

  it('stays on Home when only files were given and none could be held', async () => {
    await expect(askInChat('', [file])).resolves.toBe(false)
    expect(assign).not.toHaveBeenCalled()
  })
})

describe('reading the hand-off on /chat', () => {
  const stash = (key: string, body: object) => sessionStorage.setItem(key, JSON.stringify(body))

  it('hands the Home question over once, with the item it is about', () => {
    const about = { kind: 'issue', key: 'A-1', title: 'Fix it' }
    stash(ASK_HANDOFF_KEY, { text: ' Why? ', files: 2, at: 1_000, about })
    expect(takeHomeAsk(1_000 + HANDOFF_MAX_AGE_MS)).toEqual({
      text: 'Why?',
      files: 2,
      slot: 'home',
      about,
      send: false,
      session: null,
    })
    expect(sessionStorage.getItem(ASK_HANDOFF_KEY)).toBeNull()
    expect(takeHomeAsk(1_000)).toBeNull()
  })

  it('drops a stale or malformed question but still clears it', () => {
    stash(ASK_HANDOFF_KEY, { text: 'Why?', files: 0, at: 1_000 })
    expect(takeHomeAsk(1_001 + HANDOFF_MAX_AGE_MS)).toBeNull()
    expect(sessionStorage.getItem(ASK_HANDOFF_KEY)).toBeNull()
    stash(ASK_HANDOFF_KEY, { text: 'Why?', at: 1_000, about: { kind: 'email', title: 'x' } })
    expect(takeHomeAsk(1_000)).toEqual({
      text: 'Why?',
      files: 0,
      slot: 'home',
      about: null,
      send: false,
      session: null,
    })
  })

  it('lets the chat look at the question before it takes it', () => {
    stash(ASK_HANDOFF_KEY, { text: 'Why?', files: 0, at: 1_000, send: true })
    expect(peekHomeAsk(1_000)?.text).toBe('Why?')
    expect(takeHomeAsk(1_000)?.text).toBe('Why?')
    expect(peekHomeAsk(1_000)).toBeNull()
  })

  it('marks a question the Ask or search box asked as one to send', () => {
    stash(ASK_HANDOFF_KEY, { text: 'Why?', files: 0, at: 1_000, send: true })
    expect(takeHomeAsk(1_000)?.send).toBe(true)
  })

  it('reads a known tool once and refuses an unknown one', () => {
    stash(CHAT_TOOL_KEY, { tool: 'media', draft: ' look at this ', at: 5 })
    expect(takeHomeTool(5)).toEqual({
      tool: 'media',
      draft: 'look at this',
      files: 0,
      slot: 'home',
    })
    expect(takeHomeTool(5)).toBeNull()
    stash(CHAT_TOOL_KEY, { tool: 'shell', draft: '', at: 5 })
    expect(takeHomeTool(5)).toBeNull()
  })
})
