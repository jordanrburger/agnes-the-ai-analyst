import { useCallback, useMemo, useState } from 'react'
import { toast } from '../../patterns/toast'
import type { ChatApi } from './api'
import { fileErrorMessage, saveStamp, type FileRef } from './sessionFiles'

export type SaveState = { status: 'saving' } | { status: 'saved'; url: string }

export interface SavedEntry {
  path: string
  stamp: string
  state: SaveState
}

export interface LibrarySaves {
  stateOf: (file: FileRef) => SaveState | undefined
  entries: readonly SavedEntry[]
  save: (file: FileRef, surface: 'chip' | 'drawer') => void
  error: string | null
  clearError: () => void
}

const keyOf = (chatId: string, file: FileRef) => `${chatId}\n${file.path}\n${saveStamp(file)}`

export const useLibrarySaves = (client: ChatApi, chatId: string | null): LibrarySaves => {
  const [states, setStates] = useState<Record<string, SaveState>>({})
  const [error, setError] = useState<string | null>(null)

  const stateOf = useCallback(
    (file: FileRef) => (chatId ? states[keyOf(chatId, file)] : undefined),
    [states, chatId],
  )

  const save = useCallback(
    (file: FileRef, surface: 'chip' | 'drawer') => {
      if (!chatId) return
      const key = keyOf(chatId, file)
      if (states[key]) return
      setError(null)
      setStates((current) => ({ ...current, [key]: { status: 'saving' } }))
      client.saveFile(chatId, file.path).then(
        (saved) => {
          setStates((current) => ({
            ...current,
            [key]: { status: 'saved', url: saved.library_url || '/library' },
          }))
          toast.success('Saved to your Library')
        },
        (failure: unknown) => {
          setStates((current) =>
            Object.fromEntries(Object.entries(current).filter(([name]) => name !== key)),
          )
          if (surface === 'chip') toast.error('Could not save to Library')
          else setError(fileErrorMessage(failure, 'Could not save to Library.'))
        },
      )
    },
    [client, chatId, states],
  )

  const entries = useMemo(
    () =>
      chatId
        ? Object.entries(states).flatMap(([key, state]) => {
            const first = key.indexOf('\n')
            const last = key.lastIndexOf('\n')
            if (first < 0 || last <= first || key.slice(0, first) !== chatId) return []
            return [{ path: key.slice(first + 1, last), stamp: key.slice(last + 1), state }]
          })
        : [],
    [states, chatId],
  )
  const clearError = useCallback(() => setError(null), [])
  return { stateOf, entries, save, error, clearError }
}
