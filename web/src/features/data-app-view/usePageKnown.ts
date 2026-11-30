import { useEffect, useRef, useState } from 'react'

const CANVAS_FRAME = '.viewer-page__canvas iframe'
const CHECK_MS = 1000

function frameHasFocus(): boolean {
  const focused = document.activeElement
  return focused instanceof HTMLIFrameElement && focused.matches(CANVAS_FRAME)
}

/**
 * Whether Agnes still knows which page of the app the person sees.
 *
 * Agnes knows the page it loaded (`frameKey` changes on every load it
 * makes). Once the person works inside the app frame, or an agent command
 * runs there, the app may have moved and most apps don't say where, so the
 * page is unknown until Agnes loads one again.
 */
export function usePageKnown(frameKey: string, watching: boolean) {
  const [known, setKnown] = useState(true)
  const key = useRef(frameKey)

  useEffect(() => {
    key.current = frameKey
    setKnown(true)
    if (frameHasFocus()) (document.activeElement as HTMLElement).blur()
  }, [frameKey])

  useEffect(() => {
    if (!watching) return
    let timer: number | undefined
    const check = () => {
      if (frameHasFocus()) setKnown(false)
    }
    const onBlur = () => {
      window.clearTimeout(timer)
      timer = window.setTimeout(check, 0)
    }
    window.addEventListener('blur', onBlur)
    const poll = window.setInterval(check, CHECK_MS)
    return () => {
      window.clearTimeout(timer)
      window.clearInterval(poll)
      window.removeEventListener('blur', onBlur)
    }
  }, [watching])

  return { known, lost: () => setKnown(false) }
}
