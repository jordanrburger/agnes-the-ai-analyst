import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { clampPlace, FloatingAsk, readAskMode, saveAskMode } from './FloatingAsk'

afterEach(() => {
  window.localStorage.clear()
})

describe('clampPlace', () => {
  const area = { width: 1200, height: 700 }
  const box = { width: 440, height: 600 }

  it('keeps the window inside the app area', () => {
    expect(clampPlace({ right: -50, bottom: -50 }, area, box)).toEqual({ right: 12, bottom: 12 })
    expect(clampPlace({ right: 5000, bottom: 5000 }, area, box)).toEqual({ right: 748, bottom: 88 })
  })

  it('leaves a place that already fits', () => {
    expect(clampPlace({ right: 100, bottom: 40 }, area, box)).toEqual({ right: 100, bottom: 40 })
  })
})

describe('ask mode', () => {
  it('starts docked and remembers the floating choice', () => {
    expect(readAskMode()).toBe('dock')
    saveAskMode('float')
    expect(readAskMode()).toBe('float')
  })
})

describe('FloatingAsk', () => {
  it('shows only the pill when minimised, and the window with a move handle when open', () => {
    const area = () => document.body
    const { rerender } = render(
      <FloatingAsk area={area} expanded={false} pill={<button type="button">pill</button>}>
        <div>chat</div>
      </FloatingAsk>,
    )
    expect(screen.getByRole('button', { name: 'pill' })).toBeInTheDocument()
    expect(screen.queryByText('chat')).toBeNull()
    rerender(
      <FloatingAsk area={area} expanded pill={<button type="button">pill</button>}>
        <div>chat</div>
      </FloatingAsk>,
    )
    expect(screen.getByRole('dialog', { name: 'Ask about this app' })).toBeInTheDocument()
    const handle = screen.getByRole('button', { name: /Move the chat window/ })
    fireEvent.keyDown(handle, { key: 'ArrowLeft' })
    expect(window.localStorage.getItem('agnes.app-ask.float-place')).not.toBeNull()
  })
})
