import { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import '../../styles.css'
import { AskPalette } from '../../patterns/AskPalette'
import { askInChat } from '../../patterns/askHandoff'

let show: (() => void) | null = null
let pending = false

function AskAnywhere() {
  const [open, setOpen] = useState(pending)
  useEffect(() => {
    show = () => setOpen(true)
    pending = false
    return () => {
      show = null
    }
  }, [])
  return <AskPalette open={open} onClose={() => setOpen(false)} onSubmit={askInChat} />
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
