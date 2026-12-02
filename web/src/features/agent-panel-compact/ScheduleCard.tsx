import { ButtonInline } from '@keboola/design'
import { useQueryClient } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import {
  AppLink,
  matchesAllTerms,
  NothingFound,
  PanelFilter,
  QUICK_FILTER_THRESHOLD,
} from '../../patterns'
import type { AgentSchedulesApi } from '../agent-schedules/api'
import { cadenceWords } from '../agent-schedules/cadence'
import type { ScheduleRow } from '../agent-schedules/types'
import { useScheduleActions } from '../agent-schedules/useScheduleActions'
import { SchedulesList } from '../agent-conversation/SchedulesList'
import { sortSchedules } from '../agents-list/agentParts'
import { PanelCard } from './PanelCard'
import { PanelScheduleEditor, type ScheduleTarget } from './PanelScheduleEditor'

const cadenceOf = (s: ScheduleRow) =>
  cadenceWords(s.schedule_label, s.schedule, s.next_run_at, s.timezone)

export function ScheduleCard({
  slug,
  schedules,
  client,
  onChanged,
  manage,
  runsAvailable,
  editHref,
  editor,
  edit,
  onEditDone,
  title = 'Schedule',
  extra,
}: {
  title?: string
  extra?: ReactNode
  slug: string
  schedules: ScheduleRow[]
  client: AgentSchedulesApi
  onChanged: () => void
  manage: boolean
  runsAvailable: boolean
  editHref?: string
  editor?: { api: ApiClient; agentId: string }
  edit?: { id: string; prompt: boolean } | null
  onEditDone?: () => void
}) {
  const queryClient = useQueryClient()
  const [query, setQuery] = useState('')
  const [picked, setTarget] = useState<ScheduleTarget | null>(null)
  const actions = useScheduleActions({
    slug,
    client,
    onChanged,
    onStarted: () =>
      void queryClient.invalidateQueries({ queryKey: ['agent-panel-activity', slug] }),
  })
  const inPanel = Boolean(editor && manage)
  const linked: ScheduleTarget | null =
    edit && inPanel
      ? { kind: 'edit', id: edit.id, ...(edit.prompt ? { focus: 'prompt' as const } : {}) }
      : null
  const target = picked ?? linked
  if (schedules.length === 0 && !inPanel) return null
  const sorted = sortSchedules(schedules)
  const shown = query
    ? sorted.filter((s) => matchesAllTerms([s.name, cadenceOf(s)], query))
    : sorted
  const only = sorted.length === 1 ? sorted[0] : undefined
  const paused = sorted.filter((s) => !s.enabled).length
  return (
    <PanelCard
      card="schedule"
      title={title}
      expanded={target !== null}
      summary={
        sorted.length === 0
          ? 'None yet'
          : only
            ? `${cadenceOf(only)}${only.enabled ? '' : ' · Paused'}`
            : `${sorted.length} schedules${paused > 0 ? ` · ${paused} paused` : ''}`
      }
    >
      {sorted.length > QUICK_FILTER_THRESHOLD || query ? (
        <PanelFilter search={{ label: 'Find a schedule', value: query, onChange: setQuery }} />
      ) : null}
      {sorted.length === 0 ? null : shown.length === 0 ? (
        <NothingFound term={query} filtered={false} onClear={() => setQuery('')} />
      ) : (
        <SchedulesList
          schedules={shown}
          canRun={(s) => manage && runsAvailable && actions.canRun(s)}
          runPending={actions.runPending}
          onRun={(s) => actions.runNow.mutate(s)}
          menuFor={(s) =>
            manage
              ? [
                  ...(inPanel
                    ? [{ label: 'Edit…', onSelect: () => setTarget({ kind: 'edit', id: s.id }) }]
                    : editHref
                      ? [
                          {
                            label: 'Edit…',
                            href: `${editHref}&edit=${encodeURIComponent(s.id)}`,
                          },
                        ]
                      : []),
                  ...actions.menu(s),
                ]
              : []
          }
        />
      )}
      {editor && target ? (
        <PanelScheduleEditor
          api={editor.api}
          agentId={editor.agentId}
          slug={slug}
          target={target}
          onDone={(saved) => {
            setTarget(null)
            onEditDone?.()
            if (saved) onChanged()
          }}
        />
      ) : null}
      {inPanel && !target ? (
        <div className="sched-list__more">
          <ButtonInline color="link" onClick={() => setTarget({ kind: 'new' })}>
            Add schedule
          </ButtonInline>
        </div>
      ) : null}
      {editHref && !inPanel ? (
        <div className="sched-list__more">
          <ButtonInline color="link" asChild>
            <AppLink href={editHref}>Manage schedules</AppLink>
          </ButtonInline>
        </div>
      ) : null}
      {extra}
      {actions.confirmRemove}
    </PanelCard>
  )
}
