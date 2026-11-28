import { useCallback, useEffect, useState } from 'react'
import { useNarrow } from '../../patterns'
import { useLookNext } from '../../patterns/look'
import {
  PANEL_DOCK_QUERY,
  PANEL_DOCK_QUERY_NEXT,
  readPanelChoice,
  rememberPanelChoice,
} from './model'

const SHEET_STEP = '__agentPanelSheet'

const stepState = () => (window.history.state ?? {}) as Record<string, unknown>

export function useHistoryStep(step: string, open: boolean, close: () => void) {
  const [reloaded] = useState(() => stepState()[step] === true)
  useEffect(() => {
    if (reloaded) window.history.back()
  }, [reloaded])
  useEffect(() => {
    if (!open) return
    window.history.pushState({ ...stepState(), [step]: true }, '')
    const onPop = () => {
      if (!stepState()[step]) close()
    }
    window.addEventListener('popstate', onPop)
    return () => {
      window.removeEventListener('popstate', onPop)
      if (stepState()[step]) window.history.back()
    }
  }, [step, open, close])
}

export function useAgentPanel(startsOpen = true, dockQuery?: string) {
  const lookQuery = useLookNext() ? PANEL_DOCK_QUERY_NEXT : PANEL_DOCK_QUERY
  const docked = useNarrow(dockQuery ?? lookQuery)
  const [choice, setChoice] = useState<boolean | null>(readPanelChoice)
  const [sheet, setSheet] = useState(false)
  const open = docked ? (choice ?? startsOpen) : sheet
  const closeSheet = useCallback(() => setSheet(false), [])
  useHistoryStep(SHEET_STEP, !docked && sheet, closeSheet)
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
