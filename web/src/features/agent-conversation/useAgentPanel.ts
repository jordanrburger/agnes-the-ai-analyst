import { useCallback, useState } from 'react'
import { useNarrow } from '../../patterns'
import { useLookNext } from '../../patterns/look'
import {
  PANEL_DOCK_QUERY,
  PANEL_DOCK_QUERY_NEXT,
  readPanelChoice,
  rememberPanelChoice,
} from './model'

export function useAgentPanel(startsOpen = true, dockQuery?: string) {
  const lookQuery = useLookNext() ? PANEL_DOCK_QUERY_NEXT : PANEL_DOCK_QUERY
  const docked = useNarrow(dockQuery ?? lookQuery)
  const [choice, setChoice] = useState<boolean | null>(readPanelChoice)
  const [sheet, setSheet] = useState(false)
  const open = docked ? (choice ?? startsOpen) : sheet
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
