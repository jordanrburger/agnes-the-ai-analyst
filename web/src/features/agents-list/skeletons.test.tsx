import { render } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { AGENTS_SHAPE_SCRIPT, AgentListSkeleton, compactFromLocation } from './skeletons'

describe('compact list skeleton', () => {
  afterEach(() => window.history.replaceState(null, '', '/'))

  it('reads a hidden preview from the address', () => {
    window.history.replaceState(null, '', '/agents?preview=hide')
    expect(compactFromLocation()).toBe(true)
    window.history.replaceState(null, '', '/agents?open=a1')
    expect(compactFromLocation()).toBe(false)
  })

  it('draws compact rows from the remembered display when the address names none', () => {
    window.localStorage.setItem('agnes.agents.display', JSON.stringify({ preview: 'hide' }))
    window.history.replaceState(null, '', '/agents?open=a1')
    expect(compactFromLocation()).toBe(true)
    window.localStorage.clear()
  })

  it('marks the first paint compact before the bundle runs', () => {
    expect(AGENTS_SHAPE_SCRIPT).toContain("q.get('preview')")
    expect(AGENTS_SHAPE_SCRIPT).toContain('agnes.agents.display')
    expect(AGENTS_SHAPE_SCRIPT).toContain("setAttribute('data-compact','')")
  })

  it('draws compact skeleton rows in the list', () => {
    const { container } = render(<AgentListSkeleton rows={2} compact />)
    expect(container.querySelector('.agents-skeleton__list')).toHaveAttribute('data-compact')
  })
})
