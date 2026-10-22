import { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import '../../styles.css'
import { AskPalette } from '../../patterns/AskPalette'
import { readAskContext, withAskContext, type AskContext } from '../../patterns/askContext'
import { askInChat } from '../../patterns/askHandoff'

let show: (() => void) | null = null
let pending = false

function AskAnywhere() {
  const [open, setOpen] = useState(pending)
  const [context, setContext] = useState<AskContext | null>(() => readAskContext())
  useEffect(() => {
    show = () => {
      setContext(readAskContext())
      setOpen(true)
    }
    pending = false
    return () => {
      show = null
    }
  }, [])
  return (
    <AskPalette
      open={open}
      onClose={() => setOpen(false)}
      context={context}
      onClearContext={() => setContext(null)}
      onSubmit={(text) => void askInChat(withAskContext(text, context))}
    />
  )
}

export function openAskPalette() {
  if (show) {
    show()
    return
  }
  pending = true
  const host = document.createElement('div')
  host.className = 'tailwindcss-preflight'
  document.body.appendChild(host)
  createRoot(host).render(<AskAnywhere />)
}
