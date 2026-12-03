import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState, type ReactNode } from 'react'
import type { DetailSection } from '../../patterns'
import {
  useFormSections,
  type FormField,
  type FormSection,
  type FormValues,
} from '../../patterns/FormPage'
import { ReaderSettingsForm } from './ReaderSettingsForm'
import type { ApiClient } from '../../api/client'
import { detailTarget } from '../artifact-brain/types'
import { useMarkFinal, type MarkFinalTarget } from '../artifact-brain/useMarkFinal'
import { LeaveGuard } from '../../patterns/leaveGuard'
import { toast } from '../../patterns/toast'
import { KEYS, type ArtifactDetail, type ArtifactDetailApi, type PageContext } from './api'
import {
  MENU_FIELD,
  PRESENTATION_OPTIONS,
  chatBody,
  chatValues,
  lifecycleBody,
  lifecycleValues,
  readersBody,
  readersStatus,
  readersValues,
} from './settings'

export interface SettingsSections {
  sections: (artifact: ArtifactDetail, context: PageContext, brand: string) => DetailSection[]
  guard: ReactNode
  markFinalDialog: ReactNode
  openMarkFinal: (targets: MarkFinalTarget[]) => void
  dirty: boolean
}

const slidesIntro = (slides: number | null | undefined, presentation: string | null | undefined) =>
  slides ? (
    <p>
      <strong>Slides by the author.</strong> This document marks {slides} slides of its own;
      presentation mode plays them exactly as written.
      {presentation === 'start' ? '' : ' Choose “Open as a presentation” so readers start in it.'}
    </p>
  ) : slides === 0 ? (
    <p>
      <strong>Not built as slides.</strong> Presentation mode cuts this document into slides itself,
      at its horizontal rules or main headings. A deck published with each slide marked (
      <code>{'<section class="slide">'}</code>) plays as its author laid it out.
    </p>
  ) : null

export function useSettingsSections(
  api: ApiClient,
  client: ArtifactDetailApi,
  artifactId: string,
  redesigned = false,
  reminderOwner = false,
  agentProfiles = false,
  statusOn = true,
): SettingsSections {
  const forms = useFormSections()
  const formRecord = useRef<{ artifact: ArtifactDetail; context: PageContext } | null>(null)
  const queryClient = useQueryClient()
  const agents = useQuery({
    queryKey: ['artifact-detail', artifactId, 'reminder-agents'],
    queryFn: () => client.reminderAgents(),
    enabled: redesigned && reminderOwner && agentProfiles,
  })
  const [finalKey, setFinalKey] = useState(0)
  const finalWait = useRef<{ resolve: () => void } | null>(null)
  const markFinal = useMarkFinal(api, {
    onDone: () => {
      void queryClient.invalidateQueries({ queryKey: KEYS.detail(artifactId) })
      finalWait.current?.resolve()
      finalWait.current = null
    },
    onCancel: () => {
      finalWait.current?.resolve()
      finalWait.current = null
      setFinalKey((n) => n + 1)
    },
  })
  const saved = (message: string) => {
    toast.success(message)
    void queryClient.invalidateQueries({ queryKey: KEYS.detail(artifactId) })
  }
  const save = async (
    body: Parameters<ArtifactDetailApi['updateSettings']>[1],
    message: string,
  ) => {
    if (Object.keys(body).length === 0) {
      toast('Nothing to save', 'info')
      return
    }
    await client.updateSettings(artifactId, body)
    saved(message)
  }

  return {
    markFinalDialog: markFinal.element,
    openMarkFinal: (targets) => markFinal.open(targets),
    guard: redesigned ? <LeaveGuard dirty={forms.dirty} tabParam="page" /> : forms.guard,
    dirty: forms.dirty,
    sections: (currentArtifact, currentContext, brand) => {
      const record =
        currentContext.settings_redesign_enabled &&
        forms.dirty &&
        formRecord.current?.artifact.id === currentArtifact.id
          ? formRecord.current
          : { artifact: currentArtifact, context: currentContext }
      formRecord.current = record
      const { artifact } = record
      const context = currentContext
      const key = String(artifact.updated_at ?? '')
      const recordKey = context.settings_redesign_enabled ? artifact.id : key
      const enforced = Boolean(currentArtifact.expiry_reminder_enforced)
      const owner = context.level === 'owner' || context.level === 'admin'
      const lifecycleInitial = lifecycleValues(
        artifact,
        redesigned && reminderOwner
          ? (artifact.expiry_reminder_agent_id ?? '')
          : (record.context.remind_agent_ref ?? ''),
        redesigned,
      )
      const agentOptions = [
        { value: '', label: 'Do not send to an agent' },
        ...(agents.data ?? []).map((agent) => ({
          value: agent.id,
          label: agent.name || agent.slug || 'Unnamed agent',
        })),
      ]
      const assignedAgent = artifact.expiry_reminder_agent_id
      if (assignedAgent && !agentOptions.some((option) => option.value === assignedAgent))
        agentOptions.push({
          value: assignedAgent,
          label: record.context.remind_agent_ref || 'Currently selected agent',
        })
      const lifecycleFields: FormField[] = [
        {
          kind: 'select',
          name: 'status',
          label: 'Status',
          options: [
            { value: 'draft', label: 'Draft' },
            { value: 'final', label: 'Final' },
          ],
        },
        {
          kind: 'text',
          type: 'date',
          name: 'expires_at',
          label: 'Valid until',
          help: context.settings_redesign_enabled
            ? 'After this date, content is marked as out of date. Access and live data stay unchanged.'
            : undefined,
          visibleWhen: (values) => values.status === 'final',
        },
        enforced
          ? {
              kind: 'readonly',
              name: 'expiry_reminder_days',
              label: redesigned
                ? 'Remind me before validity ends (days)'
                : 'Remind before expiry (days)',
              value: String(currentArtifact.effective_expiry_reminder_days ?? ''),
              help: 'An admin enforces one reminder lead time for every artifact.',
            }
          : {
              kind: 'number',
              name: 'expiry_reminder_days',
              label: redesigned
                ? 'Remind me before validity ends (days)'
                : 'Remind before expiry (days)',
              min: 0,
              max: 365,
              help: redesigned
                ? `Choose when to send a reminder before validity ends. The currently effective lead time is ${artifact.effective_expiry_reminder_days ?? '—'} days.`
                : `0 turns reminders off; leave blank for the instance default (${artifact.effective_expiry_reminder_days ?? '—'} days).`,
            },
        redesigned && reminderOwner
          ? {
              kind: 'select',
              name: 'expiry_reminder_agent_id',
              label: 'Reminder agent',
              options: agentOptions,
              help: agents.isError
                ? 'Could not load agents. Your current choice is preserved; reload to try again.'
                : agents.isPending && agentProfiles
                  ? 'Loading available agents…'
                  : 'Choose an agent you can run. The reminder uses the artifact owner’s access.',
            }
          : owner && !redesigned
            ? {
                kind: 'text',
                name: 'expiry_reminder_agent_id',
                label: 'Send to agent',
                placeholder: 'Agent slug (optional)',
              }
            : {
                kind: 'readonly',
                name: 'expiry_reminder_agent_id',
                label: 'Send to agent',
                value: context.remind_agent_ref || '—',
                help: 'Only the owner can choose the agent — it runs as the owner.',
              },
        { kind: 'toggle', name: 'expiry_remind_editors', label: 'Also remind editors' },
      ]
      const items = record.context.reader_menu_items ?? []
      const readersInitial = readersValues(artifact, items)
      const readerFields: FormField[] = [
        {
          kind: 'select',
          name: 'presentation',
          label: 'Presentation',
          options: PRESENTATION_OPTIONS,
          help: 'Whether readers can turn this document into a slide presentation.',
        },
        {
          kind: 'toggle',
          name: 'reader_menu',
          label: 'Show document menu',
          help: 'A small menu on the document: copy link, comment, versions, present and more.',
        },
        ...items.map((item): FormField => ({
          kind: 'toggle',
          name: `${MENU_FIELD}${item.key}`,
          label: `${item.group_label} · ${item.label}`,
          help: item.hint ?? undefined,
          visibleWhen: (values: FormValues) => values.reader_menu === true,
        })),
      ]
      const hidden = items.filter((item) => !item.checked).length
      const chatInitial = chatValues(artifact)
      const limits = context.chat_questions_limits
      const formBody = (section: FormSection, key: string) =>
        forms.body(
          redesigned
            ? {
                id: section.id,
                title: section.title,
                body: (onDirtyChange) => (
                  <ReaderSettingsForm
                    section={{
                      ...section,
                      submitLabel:
                        section.id === 'readers'
                          ? 'Save reader experience'
                          : section.id === 'chat'
                            ? `Save Ask ${brand}`
                            : 'Save publication settings',
                    }}
                    menuItems={section.id === 'readers' ? items : undefined}
                    onDirtyChange={onDirtyChange}
                  />
                ),
              }
            : section,
          key,
        )
      const sections: DetailSection[] = [
        {
          id: 'lifecycle',
          title: redesigned ? 'Publication & review' : 'Lifecycle',
          meta: artifact.status === 'final' ? 'Final' : 'Draft',
          collapsible: 'closed',
          body: formBody(
            {
              id: 'lifecycle',
              title: redesigned ? 'Publication & review' : 'Lifecycle',
              revision: key,
              disableSubmitUntilDirty: context.settings_redesign_enabled,
              intro: context.settings_redesign_enabled
                ? 'Final marks a completed creation phase for the current published version. You can keep editing. Validity, sharing and live data remain separate; unpublished edits are not included.'
                : 'Draft — work in progress; you can still change anything. Final — the finished, agreed version; readers see a Final badge. Expiry marks the content as out of date; it does not remove access or stop live data.',
              fields: lifecycleFields,
              values: lifecycleInitial,
              onSubmit: (values) => {
                const body = lifecycleBody(
                  values,
                  lifecycleInitial,
                  enforced,
                  redesigned ? reminderOwner : owner,
                  context.settings_redesign_enabled,
                )
                if (
                  body.status === 'final' &&
                  artifact.status !== 'final' &&
                  artifact.brain_available
                ) {
                  return new Promise<void>((resolve) => {
                    finalWait.current = { resolve }
                    markFinal.open([detailTarget(artifact.id, artifact)], body)
                  })
                }
                return save(
                  body,
                  redesigned ? 'Publication settings saved.' : 'Lifecycle settings saved.',
                )
              },
            },
            `${recordKey}:${finalKey}`,
          ),
        },
        {
          id: 'pd-readers',
          title: redesigned ? 'How readers see it' : 'For readers',
          meta: readersStatus(artifact, context.author_slides, hidden),
          collapsible: 'open',
          body: formBody(
            {
              id: 'readers',
              title: redesigned ? 'How readers see it' : 'For readers',
              revision: key,
              disableSubmitUntilDirty: context.settings_redesign_enabled,
              intro: (
                <>
                  <p>
                    {redesigned
                      ? 'Choose how the document opens and which actions its menu offers.'
                      : 'What readers see when they open this document, including its presentation and menu shortcuts.'}
                  </p>
                  {redesigned ? (
                    context.author_slides ? (
                      <p>
                        This document includes {context.author_slides} slides prepared by its
                        author.
                      </p>
                    ) : (
                      <p>
                        Presentation mode divides the document into slides using its headings and
                        page breaks.
                      </p>
                    )
                  ) : (
                    slidesIntro(context.author_slides, artifact.presentation)
                  )}
                  <p>
                    {redesigned
                      ? 'Menu visibility does not change who can open the document or use its features.'
                      : 'Hiding a shortcut does not restrict access through its URL.'}
                  </p>
                </>
              ),
              fields: readerFields,
              values: readersInitial,
              onSubmit: (values) =>
                save(
                  readersBody(values, items, artifact.reader_menu_hidden),
                  'Reader experience saved.',
                ),
            },
            recordKey,
          ),
        },
      ]
      if (context.chat_switch)
        sections.push({
          id: 'pd-chat',
          title: `Ask ${brand}`,
          meta: artifact.chat_enabled ? 'On' : 'Off',
          collapsible: 'open',
          body: formBody(
            {
              id: 'chat',
              title: `Ask ${brand}`,
              revision: key,
              disableSubmitUntilDirty: context.settings_redesign_enabled,
              intro: `A companion chat beside the document, grounded in what the reader sees. Turning it on adds “Ask ${brand}” to the reader menu and to this page.`,
              fields: [
                {
                  kind: 'toggle',
                  name: 'chat_enabled',
                  label: `Ask ${brand} on this document`,
                  help: 'Readers can ask questions about the document, side by side with it.',
                },
                {
                  kind: 'select',
                  name: 'chat_agent_id',
                  label: 'Agent',
                  options: (context.chat_agent_options ?? []).map((o) => ({
                    value: o.value,
                    label: o.label,
                  })),
                  help: 'Optional. A pinned agent lends only its instructions — each reader chats with their own access, never the agent owner’s. Only agents you own are listed.',
                },
                {
                  kind: 'multiline',
                  name: 'chat_suggested_questions',
                  label: 'Suggested questions',
                  placeholder: 'What changed since last quarter?',
                  help: limits
                    ? `One question per line, up to ${limits.max} — short, concrete questions a reader would ask, at most ${limits.max_chars} characters each. Readers get them as chips that fill the question in for them to send.`
                    : undefined,
                },
              ],
              values: chatInitial,
              onSubmit: (values) =>
                save(chatBody(values, chatInitial), `Ask ${brand} settings saved.`),
            },
            recordKey,
          ),
        })
      return statusOn ? sections : sections.filter((section) => section.id !== 'lifecycle')
    },
  }
}
