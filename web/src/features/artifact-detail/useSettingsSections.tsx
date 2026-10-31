import { useQueryClient } from '@tanstack/react-query'
import { useRef, type ReactNode } from 'react'
import type { DetailSection } from '../../patterns'
import { useFormSections, type FormField, type FormValues } from '../../patterns/FormPage'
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
  client: ArtifactDetailApi,
  artifactId: string,
  redesigned = false,
): SettingsSections {
  const forms = useFormSections()
  const formRecord = useRef<{ artifact: ArtifactDetail; context: PageContext } | null>(null)
  const queryClient = useQueryClient()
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
      const lifecycleInitial = lifecycleValues(artifact, record.context.remind_agent_ref ?? '')
      const lifecycleFields: FormField[] = [
        context.settings_redesign_enabled
          ? {
              kind: 'readonly',
              name: 'status',
              label: 'Status',
              value: artifact.status === 'final' ? 'Final' : 'Draft',
            }
          : {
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
          visibleWhen: (values) =>
            context.settings_redesign_enabled
              ? artifact.status === 'final'
              : values.status === 'final',
        },
        enforced
          ? {
              kind: 'readonly',
              name: 'expiry_reminder_days',
              label: 'Remind before expiry (days)',
              value: String(currentArtifact.effective_expiry_reminder_days ?? ''),
              help: 'An admin enforces one reminder lead time for every artifact.',
            }
          : {
              kind: 'number',
              name: 'expiry_reminder_days',
              label: 'Remind before expiry (days)',
              min: 0,
              max: 365,
              help: `0 turns reminders off; leave blank for the instance default (${artifact.effective_expiry_reminder_days ?? '—'} days).`,
            },
        owner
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
      const sections: DetailSection[] = [
        {
          id: 'lifecycle',
          title: 'Lifecycle',
          meta: artifact.status === 'final' ? 'Final' : 'Draft',
          collapsible: 'closed',
          body: forms.body(
            {
              id: 'lifecycle',
              title: 'Lifecycle',
              revision: key,
              disableSubmitUntilDirty: context.settings_redesign_enabled,
              intro: context.settings_redesign_enabled
                ? 'Final marks the current published version as ready for use. You can keep editing it; sharing and live data stay unchanged. Unpublished edits are not included.'
                : 'Draft — work in progress; you can still change anything. Final — the finished, agreed version; readers see a Final badge. Expiry marks the content as out of date; it does not remove access or stop live data.',
              fields: lifecycleFields,
              values: lifecycleInitial,
              onSubmit: (values) =>
                save(
                  lifecycleBody(
                    values,
                    lifecycleInitial,
                    enforced,
                    owner,
                    context.settings_redesign_enabled,
                  ),
                  'Saved',
                ),
            },
            recordKey,
          ),
        },
        {
          id: 'pd-readers',
          title: 'For readers',
          meta: readersStatus(artifact, context.author_slides, hidden),
          collapsible: 'open',
          body: forms.body(
            {
              id: 'readers',
              title: 'For readers',
              revision: key,
              disableSubmitUntilDirty: context.settings_redesign_enabled,
              intro: (
                <>
                  <p>
                    What a reader sees when they open this document — whether it plays as a slide
                    presentation, whether the document menu shows, and which of its shortcuts you
                    choose to show.
                  </p>
                  {slidesIntro(context.author_slides, artifact.presentation)}
                  <p>Hiding a shortcut does not restrict access through its URL.</p>
                </>
              ),
              fields: readerFields,
              values: readersInitial,
              onSubmit: (values) => save(readersBody(values, items), 'Saved'),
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
          body: forms.body(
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
              onSubmit: (values) => save(chatBody(values, chatInitial), 'Saved'),
            },
            recordKey,
          ),
        })
      return sections
    },
  }
}
