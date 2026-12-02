import { useEffect, useState } from 'react'
import { QUICK_SEARCH_INPUT_ID, QuickSearchDialog } from './QuickSearchDialog'

const TRIGGERS = '#rail-search-trigger, [data-search-trigger]'

const isOpenKey = (event: KeyboardEvent) =>
  (event.metaKey || event.ctrlKey) &&
  !event.altKey &&
  !event.shiftKey &&
  (event.key === 'k' || event.key === 'K')

export const QuickSearch = () => {
  const [open, setOpen] = useState(false)
  const [round, setRound] = useState(0)

  useEffect(() => {
    const show = () => {
      setRound((n) => n + 1)
      setOpen(true)
    }
    const onKey = (event: KeyboardEvent) => {
      if (!event.isTrusted || !isOpenKey(event)) return
      event.preventDefault()
      event.stopImmediatePropagation()
      if (document.getElementById(QUICK_SEARCH_INPUT_ID)) setOpen(false)
      else show()
    }
    const onClick = (event: MouseEvent) => {
      if (!(event.target instanceof Element) || !event.target.closest(TRIGGERS)) return
      event.preventDefault()
      event.stopImmediatePropagation()
      show()
    }
    document.addEventListener('keydown', onKey, true)
    document.addEventListener('click', onClick, true)
    return () => {
      document.removeEventListener('keydown', onKey, true)
      document.removeEventListener('click', onClick, true)
    }
  }, [])

  if (round === 0) return null
  return <QuickSearchDialog key={round} open={open} onClose={() => setOpen(false)} />
}
