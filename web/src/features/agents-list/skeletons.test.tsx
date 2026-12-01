import { render } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import {
  AGENTS_SHAPE_SCRIPT,
  AgentListSkeleton,
  compactFromLocation,
  displayFromLocation,
} from './skeletons'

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
    const firstPaint = (search: string, attribute = 'data-compact') => {
      window.history.replaceState(null, '', `/agents${search}`)
      const host = document.createElement('div')
      const tag = document.createElement('script')
      host.appendChild(tag)
      Object.defineProperty(document, 'currentScript', { configurable: true, get: () => tag })
      try {
        new Function(AGENTS_SHAPE_SCRIPT)()
      } finally {
        Reflect.deleteProperty(document, 'currentScript')
      }
      return host.hasAttribute(attribute)
    }
    window.localStorage.setItem('agnes.agents.display', JSON.stringify({ preview: 'hide' }))
    expect(firstPaint('')).toBe(true)
    expect(firstPaint('?order=name')).toBe(false)
    window.localStorage.clear()
    expect(firstPaint('?preview=hide')).toBe(true)
    expect(firstPaint('?view=scheduled', 'data-no-display')).toBe(true)
    expect(firstPaint('', 'data-no-display')).toBe(false)
    const bootstrap = document.createElement('script')
    bootstrap.id = 'agnes-bootstrap'
    bootstrap.type = 'application/json'
    bootstrap.textContent = JSON.stringify({ switches: { simple_agents_list: true } })
    document.body.appendChild(bootstrap)
    try {
      expect(firstPaint('?view=templates', 'data-no-display')).toBe(false)
      expect(displayFromLocation()).toBe(true)
    } finally {
      bootstrap.remove()
    }
  })
})
