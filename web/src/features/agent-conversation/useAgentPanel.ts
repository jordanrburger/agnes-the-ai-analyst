import { useCallback, useEffect, useRef, useState } from 'react'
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

const commitPendingEdit = () => {
  const active = document.activeElement
  if (active instanceof HTMLElement && active.closest('[data-side-panel]')) active.blur()
}

export function useHistoryStep(
  step: string,
  open: boolean,
  close: () => void,
  reopen?: () => void,
) {
  const openRef = useRef(open)
  openRef.current = open
  const closeRef = useRef(close)
  closeRef.current = close
  const reopenRef = useRef(reopen)
  reopenRef.current = reopen
  const [reloaded] = useState(() => stepState()[step] === true)
  useEffect(() => {
    if (reloaded) window.history.back()
  }, [reloaded])
  useEffect(() => {
    const onPop = () => {
      const marked = stepState()[step] === true
      if (!marked && openRef.current) {
        commitPendingEdit()
        closeRef.current()
      } else if (marked && !openRef.current) {
        if (reopenRef.current) reopenRef.current()
        else window.history.back()
      }
    }
    window.addEventListener('popstate', onPop)
    return () => window.removeEventListener('popstate', onPop)
  }, [step])
  useEffect(() => {
    if (!open) return
    if (!stepState()[step]) window.history.pushState({ ...stepState(), [step]: true }, '')
    return () => {
      if (stepState()[step]) window.history.back()
    }
  }, [step, open])
}

export function useAgentPanel(startsOpen = true, dockQuery?: string) {
  const lookQuery = useLookNext() ? PANEL_DOCK_QUERY_NEXT : PANEL_DOCK_QUERY
  const docked = useNarrow(dockQuery ?? lookQuery)
  const [choice, setChoice] = useState<boolean | null>(readPanelChoice)
  const [sheet, setSheet] = useState(false)
  const open = docked ? (choice ?? startsOpen) : sheet
  const closeSheet = useCallback(() => setSheet(false), [])
  const reopenSheet = useCallback(() => setSheet(true), [])
  useHistoryStep(SHEET_STEP, !docked && sheet, closeSheet, reopenSheet)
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
