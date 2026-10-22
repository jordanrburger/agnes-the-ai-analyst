import { useCallback, useEffect, useState } from 'react'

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

export const useComposerDraft = (email: string, chatId: string | null) => {
  const key = draftKey(email, chatId)
  const [state, setState] = useState(() => ({ key, value: read(key) }))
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

  return { value, setValue, restore }
}
