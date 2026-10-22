import { useState, type KeyboardEvent, type PointerEvent } from 'react'

export function returnFocus(el: HTMLElement | null | undefined, quiet: boolean) {
  if (!el) return
  el.focus({ preventScroll: true, ...(quiet ? { focusVisible: false } : {}) } as FocusOptions)
}

export interface PointerOpen {
  triggerProps: {
    onPointerDown: (e: PointerEvent<HTMLElement>) => void
    onKeyDown: (e: KeyboardEvent<HTMLElement>) => void
  }
  openedByPointer: () => boolean
  onCloseAutoFocus: (event: Event) => void
}

function pointerOpen(): PointerOpen {
  let byPointer = false
  let trigger: HTMLElement | null = null
  return {
    triggerProps: {
      onPointerDown: (e) => {
        byPointer = true
        trigger = e.currentTarget
      },
      onKeyDown: (e) => {
        byPointer = false
        trigger = e.currentTarget
      },
    },
    openedByPointer: () => byPointer,
    onCloseAutoFocus: (event) => {
      if (!byPointer || !trigger) return
      event.preventDefault()
      returnFocus(trigger, true)
    },
  }
}

export function usePointerOpen(): PointerOpen {
  const [state] = useState(pointerOpen)
  return state
}
