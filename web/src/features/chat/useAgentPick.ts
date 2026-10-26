import { useCallback, useState } from 'react'

interface Pick {
  chatId: string | null
  id: string | null
  key: string | null
  refused: boolean
}

export const useAgentPick = (chatId: string | null) => {
  const [state, setState] = useState<Pick>({ chatId, id: null, key: null, refused: false })
  const current: Pick =
    state.chatId === chatId ? state : { chatId, id: null, key: null, refused: false }
  const pick = useCallback(
    (id: string | null, key: string | null) => setState({ chatId, id, key, refused: false }),
    [chatId],
  )
  const refuse = useCallback(
    () =>
      setState((prev) =>
        prev.chatId === chatId
          ? { ...prev, refused: true }
          : { chatId, id: null, key: null, refused: true },
      ),
    [chatId],
  )
  return { id: current.id, key: current.key, refused: current.refused, pick, refuse }
}

export type AgentPick = ReturnType<typeof useAgentPick>
