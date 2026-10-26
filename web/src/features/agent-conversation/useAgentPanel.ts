import { useCallback, useState } from 'react'
import { useNarrow } from '../../patterns'
import { useLookNext } from '../../patterns/look'
import {
  PANEL_DOCK_QUERY,
  PANEL_DOCK_QUERY_NEXT,
  readPanelChoice,
  rememberPanelChoice,
} from './model'

export function useAgentPanel() {
  const docked = useNarrow(useLookNext() ? PANEL_DOCK_QUERY_NEXT : PANEL_DOCK_QUERY)
  const [choice, setChoice] = useState<boolean | null>(readPanelChoice)
  const [sheet, setSheet] = useState(false)
  const open = docked ? (choice ?? true) : sheet
  const set = useCallback(
    (next: boolean | 'toggle') => {
      const value = next === 'toggle' ? !open : next
      if (docked) {
        setChoice(value)
        rememberPanelChoice(value)
      } else setSheet(value)
    },
    [docked, open],
  )
  return { docked, open, set }
}
