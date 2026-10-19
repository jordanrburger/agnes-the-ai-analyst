import { useCallback, useState } from 'react'
import { useNarrow } from '../../patterns'
import { PANEL_DOCK_QUERY, readPanelChoice, rememberPanelChoice } from './model'

export function useAgentPanel() {
  const docked = useNarrow(PANEL_DOCK_QUERY)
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
