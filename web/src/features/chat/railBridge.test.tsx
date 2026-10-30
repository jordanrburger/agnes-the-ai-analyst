import { afterEach, describe, expect, it, vi } from 'vitest'
import { AGENT_CONVERSATIONS_UPDATED, reloadRail } from './railBridge'

const framedIn = (origin: string) => {
  const parentDocument = document.implementation.createHTMLDocument('agents')
  const history = { reload: vi.fn() }
  const parent = { location: { origin }, document: parentDocument, railChatHistory: history }
  vi.spyOn(window, 'parent', 'get').mockReturnValue(parent as unknown as Window)
  const updated = vi.fn()
  parentDocument.addEventListener(AGENT_CONVERSATIONS_UPDATED, updated)
  return { history, updated }
}

describe('reloadRail', () => {
  afterEach(() => vi.restoreAllMocks())

  it('refreshes the rails of the page that frames the chat', () => {
    const { history, updated } = framedIn(window.location.origin)
    reloadRail()
    expect(history.reload).toHaveBeenCalledTimes(1)
    expect(updated).toHaveBeenCalledTimes(1)
  })

  it('leaves a page from another origin alone', () => {
    const { history, updated } = framedIn('https://elsewhere.example')
    reloadRail()
    expect(history.reload).not.toHaveBeenCalled()
    expect(updated).not.toHaveBeenCalled()
  })
})
