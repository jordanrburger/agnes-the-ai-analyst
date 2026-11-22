import { useCallback, useEffect, useState } from 'react'
import { withLinkedQuestion } from './linkedQuestion'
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

const write = (key: string, value: string): boolean => {
  try {
    if (value.trim()) sessionStorage.setItem(key, value)
    else sessionStorage.removeItem(key)
    return true
  } catch {
    return false
  }
}

const initial = (key: string, chatId: string | null) => {
  const saved = read(key)
  const { text: stashed, attachments, artifacts } = takeSignInDraft(chatId)
  const recovered = { attachments, artifacts }
  if (!stashed) return { value: saved, recovered }
  const merged = saved && !stashed.includes(saved) ? `${stashed}\n\n${saved}` : stashed
  write(key, merged)
  return { value: merged, recovered }
}

export const peekComposerDraft = (email: string, chatId: string | null) =>
  read(draftKey(email, chatId))

export const seedNewChatDraft = (email: string, text: string): boolean =>
  write(draftKey(email, null), text)

export const claimNewChatDraft = (email: string, createdId: string) => {
  const from = draftKey(email, null)
  const to = draftKey(email, createdId)
  const text = read(from)
  if (!text.trim()) return
  const saved = read(to)
  const merged = saved.trim() ? `${saved.trimEnd()}\n\n${text}` : text
  if (write(to, merged)) write(from, '')
}

export const seedComposerDraft = (email: string, chatId: string, question: string) => {
  const key = draftKey(email, chatId)
  write(key, withLinkedQuestion(question, read(key)))
}

export const useComposerDraft = (email: string, chatId: string | null) => {
  const key = draftKey(email, chatId)
  const [boot] = useState(() => initial(key, chatId))
  const [state, setState] = useState(() => ({ key, value: boot.value }))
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

  const claim = useCallback((createdId: string) => claimNewChatDraft(email, createdId), [email])

  return { value, setValue, restore, claim, recovered: boot.recovered }
}
