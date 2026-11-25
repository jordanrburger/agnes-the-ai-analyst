import { useEffect, useMemo, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { createApiClient } from '../../api/client'
import { readBootstrap } from '../../bootstrap'
import { chatPreparation, usePreparedChat } from '../../features/chat/preparedChat'
import { AskPalette } from '../../patterns/AskPalette'
import { readAskContext, withAskContext, type AskContext } from '../../patterns/askContext'
import { askInChat } from '../../patterns/askHandoff'

const paletteChatPreparation = () => {
  try {
    const bootstrap = readBootstrap()
    return bootstrap.switches?.copilot_conversation_prewarm === true
      ? chatPreparation(createApiClient(bootstrap.csrf_token))
      : null
  } catch {
    return null
  }
}

let show: ((text?: string) => void) | null = null
let pending = false
let pendingText: string | undefined

function AskAnywhere() {
  const [open, setOpen] = useState(pending)
  const [text, setText] = useState(pendingText)
  const [context, setContext] = useState<AskContext | null>(() => readAskContext())
  const preparation = useMemo(() => paletteChatPreparation(), [])
  const prepared = usePreparedChat(preparation)
  const { warm, release } = prepared
  useEffect(() => {
    if (open) warm()
    else release()
  }, [open, warm, release])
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
      onSubmit={(text) =>
        void prepared
          .claim()
          .then((session) =>
            askInChat(withAskContext(text, context), [], undefined, false, session),
          )
          .then((sent) => {
            if (sent) setOpen(false)
          })
      }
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
