import { renderHook } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { useBootHandoffs, type BootHandoffsOptions } from './useBootHandoffs'

function boot(sendQuestion: boolean) {
  const options: BootHandoffsOptions = {
    chatId: 'designer-1',
    ready: true,
    question: 'Build this workflow',
    sendQuestion,
    holdQuestion: false,
    value: '',
    setValue: vi.fn(),
    setAbout: vi.fn(),
    addFiles: vi.fn(() => 0),
    submit: vi.fn(),
    openTool: vi.fn(),
    clearQuestion: vi.fn(),
    focus: vi.fn(),
    settled: vi.fn(),
  }
  renderHook(() => useBootHandoffs(options))
  return options
}

describe('a linked question at boot', () => {
  it('sends it when asked to and only puts it in the composer otherwise', () => {
    const sent = boot(true)
    expect(sent.submit).toHaveBeenCalledWith('Build this workflow')
    expect(sent.setValue).not.toHaveBeenCalled()
    expect(sent.clearQuestion).toHaveBeenCalled()
    const seeded = boot(false)
    expect(seeded.submit).not.toHaveBeenCalled()
    expect(seeded.setValue).toHaveBeenCalledWith('Build this workflow')
  })
})
