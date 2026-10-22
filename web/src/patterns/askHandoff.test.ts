import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ASK_HANDOFF_KEY, askInChat } from './askHandoff'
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

  it('stays on Home when only files were given and none could be held', async () => {
    await expect(askInChat('', [file])).resolves.toBe(false)
    expect(assign).not.toHaveBeenCalled()
  })
})
