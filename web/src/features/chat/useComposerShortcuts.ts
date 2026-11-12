import { useCallback, useEffect, useRef, type RefObject } from 'react'

const MODIFIERS: ReadonlySet<string> = new Set(['Shift', 'Control', 'Alt', 'Meta'])

const modalOpen = () =>
  [...document.querySelectorAll('dialog[open], [aria-modal="true"]')].some(
    (el) => el.getClientRects().length > 0,
  )

const selectionActive = () => {
  const selection = window.getSelection()
  return selection !== null && !selection.isCollapsed
}

export const useComposerShortcuts = ({
  textareaRef,
  canArm,
  onNewChat,
}: {
  textareaRef: RefObject<HTMLTextAreaElement | null>
  canArm: () => boolean
  onNewChat: () => void
}) => {
  const armed = useRef(false)
  const live = useRef({ canArm, onNewChat })
  useEffect(() => {
    live.current = { canArm, onNewChat }
  })

  const arm = useCallback(() => {
    armed.current = live.current.canArm()
  }, [])

  useEffect(() => {
    const disarm = () => {
      armed.current = false
    }
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') return
      if (MODIFIERS.has(event.key)) return
      const wasArmed = armed.current
      armed.current = false
      if (!wasArmed || !['n', 'N', '/'].includes(event.key)) return
      if (event.defaultPrevented || event.repeat || event.metaKey || event.ctrlKey || event.altKey)
        return
      if (event.isComposing || !live.current.canArm() || modalOpen() || selectionActive()) return
      const active = document.activeElement
      if (active && active !== document.body && active !== document.documentElement) return
      event.preventDefault()
      if (event.key === '/') textareaRef.current?.focus()
      else live.current.onNewChat()
    }
    document.addEventListener('keydown', onKey)
    document.addEventListener('compositionstart', disarm)
    document.addEventListener('pointerdown', disarm)
    window.addEventListener('blur', disarm)
    return () => {
      document.removeEventListener('keydown', onKey)
      document.removeEventListener('compositionstart', disarm)
      document.removeEventListener('pointerdown', disarm)
      window.removeEventListener('blur', disarm)
    }
  }, [textareaRef])

  return { arm }
}
