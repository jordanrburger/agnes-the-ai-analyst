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

export function useHistoryStep<T = true>(
  step: string,
  open: boolean,
  close: () => void,
  reopen?: (value: T) => void,
  value?: T,
) {
  const openRef = useRef(open)
  openRef.current = open
  const closeRef = useRef(close)
  closeRef.current = close
  const reopenRef = useRef(reopen)
  reopenRef.current = reopen
  const valueRef = useRef(value)
  valueRef.current = value
  const [reloaded] = useState(() => stepState()[step] != null)
  useEffect(() => {
    if (reloaded) window.history.back()
  }, [reloaded])
  useEffect(() => {
    const onPop = () => {
      const stored = stepState()[step]
      const marked = stored != null
      if (!marked && openRef.current) {
        commitPendingEdit()
        closeRef.current()
      } else if (marked && !openRef.current) {
        if (reopenRef.current) reopenRef.current(stored as T)
        else window.history.back()
      }
    }
    window.addEventListener('popstate', onPop)
    return () => window.removeEventListener('popstate', onPop)
  }, [step])
  useEffect(() => {
    if (!open) return
    if (stepState()[step] == null)
      window.history.pushState({ ...stepState(), [step]: valueRef.current ?? true }, '')
    return () => {
      if (stepState()[step] != null) window.history.back()
    }
  }, [step, open])
  useEffect(() => {
    if (!open || value === undefined || stepState()[step] == null) return
    window.history.replaceState({ ...stepState(), [step]: value }, '')
  }, [step, open, value])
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
