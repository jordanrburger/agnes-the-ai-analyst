import { renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { useRailAgentCount } from './useRailAgentCount'

function rail() {
  document.body.innerHTML =
    '<section id="rail-agents"><a class="rail-history-all" href="/agents">View all</a></section>'
  return document.querySelector('.rail-history-all') as HTMLElement
}

describe('useRailAgentCount', () => {
  afterEach(() => {
    document.body.innerHTML = ''
  })

  it('names how many agents the page lists, and follows the list', () => {
    const link = rail()
    const { rerender, unmount } = renderHook(({ n }) => useRailAgentCount(n), {
      initialProps: { n: 6 as number | null },
    })
    expect(link.textContent).toBe('View all 6')
    rerender({ n: 5 })
    expect(link.textContent).toBe('View all 5')
    unmount()
    expect(link.textContent).toBe('View all')
  })

  it('leaves the link alone until the list has loaded', () => {
    const link = rail()
    renderHook(() => useRailAgentCount(null))
    expect(link.textContent).toBe('View all')
  })
})
