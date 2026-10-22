import { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import '../../styles.css'
import { AskPalette } from '../../patterns/AskPalette'
import { readAskContext, withAskContext, type AskContext } from '../../patterns/askContext'
import { askInChat } from '../../patterns/askHandoff'

let show: ((text?: string) => void) | null = null
let pending = false
let pendingText: string | undefined

function AskAnywhere() {
  const [open, setOpen] = useState(pending)
  const [text, setText] = useState(pendingText)
  const [context, setContext] = useState<AskContext | null>(() => readAskContext())
  useEffect(() => {
    show = (next?: string) => {
      setContext(readAskContext())
      setText(next)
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
      initialValue={text}
      onSubmit={(text) => void askInChat(withAskContext(text, context))}
    />
  )
}

export function openAskPalette(text?: string) {
  if (show) {
    show(text)
    return
  }
  pending = true
  pendingText = text
  const host = document.createElement('div')
  host.className = 'tailwindcss-preflight'
  document.body.appendChild(host)
  createRoot(host).render(<AskAnywhere />)
}
