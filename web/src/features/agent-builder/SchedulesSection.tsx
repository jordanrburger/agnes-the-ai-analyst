import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ConfirmAction, Note, StateView } from '../../patterns'
import { BuilderSection } from '../../patterns/BuilderShell'
import {
  PersonalAgentRuns,
  personalRunsSummary,
  usePersonalAgentSettings,
} from './PersonalAgentRuns'
import { ScheduleForm } from '../agent-settings/ScheduleForm'
import { ScheduleRow } from './ScheduleRow'
import { scheduleSummary, type TemplateSchedule } from '../agent-settings/schedules'
import { TemplateSuggestion } from './TemplateSuggestion'
import { useBuilderSchedules, type ScheduleDeepLink } from '../agent-settings/useBuilderSchedules'
import { useSectionLink } from '../agent-settings/sectionLink'

export interface SchedulesSectionProps {
  number: number
  agentId: string
  slug: string | null
  isNew: boolean
  draft: boolean
  plugins: readonly string[]
  defaultOpen: boolean
  template: { suggestion: TemplateSchedule; keep: boolean; onKeep: (keep: boolean) => void } | null
  api: ApiClient
  enabled: boolean
  link: ScheduleDeepLink
  personalAgent: boolean
}

export function SchedulesSection({
  number,
  agentId,
  slug,
  isNew,
  draft,
  plugins,
  defaultOpen,
  template,
  api,
  enabled,
  link,
  personalAgent,
}: SchedulesSectionProps) {
  const sectionLink = useSectionLink('schedules', defaultOpen)
  const state = useBuilderSchedules({ api, agentId, slug, enabled, link })
  const [now] = useState(() => new Date())
  const personal = usePersonalAgentSettings(api, agentId, personalAgent)
  const summary = scheduleSummary({
    failure: state.failure,
    rows: state.rows,
    isNew,
    suggested: !!template?.keep,
    draft,
  })
  const body = () => {
    if (isNew)
      return template ? (
        <TemplateSuggestion {...template} />
      ) : (
        <Note tone="neutral">Save the draft first, then add schedules here.</Note>
      )
    if (!slug)
      return (
        <Note tone="danger">This agent has no address yet — reload the page and try again.</Note>
      )
    if (state.failure === 'disabled')
      return (
        <Note tone="neutral">
          Scheduled runs are turned off on this instance (agents are disabled) — ask an admin to
          enable them.
        </Note>
      )
    if (state.failure)
      return (
        <Note tone="danger">
          Could not load this agent’s schedules right now — try reloading the page.
        </Note>
      )
    if (state.rows === null) return <StateView state="loading" message="Loading schedules…" />
    return (
      <>
        {draft && (
          <Note tone="neutral">
            This agent is still a draft, so nothing here runs yet. Mark it <strong>Ready</strong> at
            the top and its schedules start on their own cadence.
          </Note>
        )}
        <PersonalAgentRuns state={personal} />
        {state.rows.length === 0 ? (
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            {enabled
              ? 'No scheduled runs yet. Add one below to run this agent on its own.'
              : 'No scheduled runs yet.'}
          </p>
        ) : (
          state.rows.map((row) => (
            <ScheduleRow
              key={row.id}
              agentId={agentId}
              row={row}
              now={now}
              zone={state.zone}
              state={state}
            />
          ))
        )}
        {enabled && (
          <>
            <div ref={state.formRef}>
              <ScheduleForm
                draft={state.draft}
                editedName={state.editedName}
                asked={state.asked}
                count={state.rows.length}
                skills={state.skills}
                plugins={plugins}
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
                onCancel={state.reset}
              />
            </div>
            <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
              Each run sends the prompt as a fresh background job, on your identity and the agent’s
              usual scope. Results land in its job history and webhooks.
            </p>
          </>
        )}
      </>
    )
  }
  return (
    <BuilderSection
      {...sectionLink}
      number={number}
      title="Schedules"
      note="when it runs on its own"
      summary={(state.rows?.length === 0 && personalRunsSummary(personal)) || summary}
    >
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Run this agent unattended on a cadence — each schedule sends its own prompt. Changes here
        apply right away.
      </p>
      {body()}
      <ConfirmAction
        open={state.deleting !== null}
        title={`Delete schedule “${state.deleting?.name ?? ''}”?`}
        body="Future runs stop; already-queued runs are unaffected."
        confirmLabel="Delete"
        busy={state.busy}
        onCancel={() => state.askDelete(null)}
        onConfirm={state.remove}
      />
    </BuilderSection>
  )
}
