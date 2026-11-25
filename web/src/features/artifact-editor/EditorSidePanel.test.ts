import { describe, expect, it, vi } from 'vitest'
import { panelToggles } from './EditorSidePanel'
import type { PanelTab } from './slots'

const tabs: PanelTab[] = [
  { value: 'comments', label: 'Comments', body: null },
  { value: 'assistant', label: 'Agnes', body: null },
]

function toggles(open: boolean, active: string, list = tabs) {
  const onShow = vi.fn()
  const onClose = vi.fn()
  return {
    result: panelToggles({ tabs: list, open, active, openCount: 2, onShow, onClose }),
    onShow,
    onClose,
  }
}

describe('panelToggles', () => {
  it('presses only the view that shows', () => {
    const { result } = toggles(true, 'assistant')
    expect(result.map((toggle) => [toggle.kind, toggle.open])).toEqual([
      ['comments', false],
      ['assistant', true],
    ])
    expect(result[0]?.count).toBe(2)
    expect(result[1]?.count).toBeUndefined()
  })

  it('closes from the pressed toggle and switches from the other', () => {
    const { result, onShow, onClose } = toggles(true, 'assistant')
    result[1]?.onToggle()
    expect(onClose).toHaveBeenCalled()
    result[0]?.onToggle()
    expect(onShow).toHaveBeenCalledWith('comments')
  })

  it('presses nothing while the panel is closed', () => {
    const { result, onShow } = toggles(false, 'assistant')
    expect(result.every((toggle) => !toggle.open)).toBe(true)
    result[1]?.onToggle()
    expect(onShow).toHaveBeenCalledWith('assistant')
  })

  it('falls back to the first view when the active one is gone', () => {
    const { result } = toggles(true, 'comments', [tabs[1] as PanelTab])
    expect(result).toHaveLength(1)
    expect(result[0]?.open).toBe(true)
  })
})
