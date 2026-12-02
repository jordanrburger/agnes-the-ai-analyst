import { useEffect, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { StateView } from '../../patterns'
import { ScheduleForm } from '../agent-settings/ScheduleForm'
import { focusField, useBuilderSchedules } from '../agent-settings/useBuilderSchedules'

export type ScheduleTarget = { kind: 'new' } | { kind: 'edit'; id: string; focus?: 'prompt' }

const PERSON_ACTS = ['pointerdown', 'keydown', 'touchstart'] as const

function holdFocus(target: () => HTMLElement | null): () => void {
  const back = (event: FocusEvent) => {
    const field = target()
    if (field && event.target !== field) field.focus({ preventScroll: true })
  }
  const release = () => {
    window.removeEventListener('focusin', back, true)
    for (const act of PERSON_ACTS) window.removeEventListener(act, release, true)
  }
  window.addEventListener('focusin', back, true)
  for (const act of PERSON_ACTS) window.addEventListener(act, release, true)
  return release
}

export function PanelScheduleEditor({
  api,
  agentId,
  slug,
  target,
  onDone,
}: {
  api: ApiClient
  agentId: string
  slug: string
  target: ScheduleTarget
  onDone: (saved: boolean) => void
}) {
  const state = useBuilderSchedules({ api, agentId, slug, enabled: true, link: {} })
  const [now] = useState(() => new Date())
  const loaded = useRef<string | null>(null)
  const wasBusy = useRef(false)
  const releaseFocus = useRef<(() => void) | null>(null)
  useEffect(() => () => releaseFocus.current?.(), [])
  const editId = target.kind === 'edit' ? target.id : null
  const promptFirst = target.kind === 'edit' && target.focus === 'prompt'
  const row = editId ? state.rows?.find((r) => r.id === editId) : undefined

  const loadedEnabled = useRef<boolean | null>(null)
  useEffect(() => {
    if (!row) return
    if (loaded.current !== row.id) {
      loaded.current = row.id
      loadedEnabled.current = row.enabled
      state.startEdit(row)
      if (promptFirst) {
        focusField(() => state.promptRef.current)
        releaseFocus.current?.()
        releaseFocus.current = holdFocus(() => state.promptRef.current)
      }
      return
    }
    if (loadedEnabled.current === row.enabled) return
    const held = loadedEnabled.current
    loadedEnabled.current = row.enabled
    state.setDraft((draft) => (draft.enabled === held ? { ...draft, enabled: row.enabled } : draft))
  }, [row, state, promptFirst])

  useEffect(() => {
    if (wasBusy.current && !state.busy && !state.error) onDone(true)
    wasBusy.current = state.busy
  }, [state.busy, state.error, onDone])

  const editingNow = Boolean(state.draft.editing)
  const sawEditing = useRef(false)
  useEffect(() => {
    if (!editId || state.rows === null) return
    if (!row) {
      onDone(false)
      return
    }
    if (editingNow) sawEditing.current = true
    else if (sawEditing.current && !state.busy) onDone(false)
  }, [editId, row, state.rows, editingNow, state.busy, onDone])

  if (state.rows === null) return <StateView state="loading" message="Loading schedules…" />
  if (editId && !row) return null
  return (
    <div ref={state.formRef}>
      <ScheduleForm
        draft={state.draft}
        editedName={state.editedName}
        asked={state.asked}
        count={state.rows.length}
        skills={state.skills}
        plugins={[]}
        zone={state.zone}
        now={now}
        busy={state.busy}
        error={state.error}
        nameRef={state.nameRef}
        promptRef={state.promptRef}
        onChange={state.setDraft}
        onCadence={state.setCadence}
        onSkill={state.pickSkill}
        onSave={state.save}
        cancelable
        onCancel={() => {
          state.reset()
          onDone(false)
        }}
      />
    </div>
  )
}
