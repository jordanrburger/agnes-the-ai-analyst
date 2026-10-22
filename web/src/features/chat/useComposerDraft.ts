import { useCallback, useEffect, useState } from 'react'
import { takeSignInDraft } from './signIn'

const draftKey = (email: string, chatId: string | null) =>
  `agnes-chat-composer:${email}:${chatId ?? 'new'}`

const read = (key: string) => {
  try {
    return sessionStorage.getItem(key) ?? ''
  } catch {
    return ''
  }
}

const write = (key: string, value: string) => {
  try {
    if (value.trim()) sessionStorage.setItem(key, value)
    else sessionStorage.removeItem(key)
  } catch {
    return
  }
}

const initial = (key: string, chatId: string | null) => {
  const saved = read(key)
  const stashed = takeSignInDraft(chatId)
  if (!stashed) return saved
  const merged = saved && !stashed.includes(saved) ? `${stashed}\n\n${saved}` : stashed
  write(key, merged)
  return merged
}

export const useComposerDraft = (email: string, chatId: string | null) => {
  const key = draftKey(email, chatId)
  const [state, setState] = useState(() => ({ key, value: initial(key, chatId) }))
  const value = state.key === key ? state.value : read(key)

  useEffect(() => {
    if (state.key !== key) setState({ key, value: read(key) })
  }, [key, state.key])

  const setValue = useCallback(
    (next: string) => {
      write(key, next)
      setState({ key, value: next })
    },
    [key],
  )

  const restore = useCallback(
    (text: string) =>
      setState((prev) => {
        const merged = prev.value.trim() ? prev.value : text
        write(key, merged)
        return { key, value: merged }
      }),
    [key],
  )

  const claim = useCallback(
    (createdId: string) => {
      const from = draftKey(email, null)
      const text = read(from)
      write(from, '')
      if (text.trim()) write(draftKey(email, createdId), text)
    },
    [email],
  )

  return { value, setValue, restore, claim }
}
