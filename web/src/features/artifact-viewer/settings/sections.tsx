import { validUntilDate } from '../../artifact-detail/settings'
import { Button } from '@keboola/design'
import { Menu } from '@keboola/design/icons'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import type { ApiClient } from '../../../api/client'
import { AppLink, Note, SidePanelSection } from '../../../patterns'
import { SettingGroup, SettingRow } from '../../../patterns/SettingRow'
import { toast } from '../../../patterns/toast'
import { artifactDetailApi, type SharedGroup } from '../../artifact-detail/api'
import { ROLE_LEGEND, groupAudience, roleLabel } from '../../artifact-detail/access'
import { detailTarget } from '../../artifact-brain/types'
import { useMarkFinal } from '../../artifact-brain/useMarkFinal'
import { SelectRow, SwitchRow, TextRow, useArtifactSave } from './autosave'
import {
  hiddenKeys,
  presentationOf,
  questionsBody,
  readersBody,
  remindDaysBody,
  type ArtifactWithSettings,
  type Presentation,
  type SettingsContext,
} from './model'
import { humanError } from '../../../api/errorMessages'
import { pluralize } from '../../../patterns/pluralize'
import { useBrand } from '../../../brand'

interface SaveProps {
  api: ApiClient
  id: string
  a: ArtifactWithSettings
}

export function ReachSection({
  ctx,
  owner,
  manage,
  trashed,
  isAdmin,
  groups,
  onShare,
  onData,
  onGuests,
}: {
  ctx: SettingsContext
  owner: boolean
  manage: boolean
  trashed: boolean
  isAdmin: boolean
  groups?: SharedGroup[]
  onShare: () => void
  onData: () => void
  onGuests?: () => void
}) {
  const r = ctx.reach
  const account = isAdmin && r.data.account_id && r.data.account_name ? r.data : null
  const sentence = (t: string) => (/[.!?]$/.test(t.trim()) ? t.trim() : `${t.trim()}.`)
  const who = [r.who.text, r.who.detail, r.password_badge, r.password_inert_note]
    .filter((t): t is string => !!t && t.trim() !== '')
    .map(sentence)
    .join(' ')
  return (
    <SidePanelSection title="Sharing">
      <SettingGroup>
        <SettingRow
          label="Who can open it"
          description={who}
          control={() =>
            owner && !trashed ? (
              <Button variant="secondary" size="small" onClick={onShare}>
                Share…
              </Button>
            ) : null
          }
        />
        {!manage && (
          <SettingRow
            label="Live data"
            description={
              account ? (
                <AppLink href={`/admin/users/${encodeURIComponent(account.account_id!)}`} external>
                  {r.data.text}
                </AppLink>
              ) : (
                r.data.text
              )
            }
            control={() =>
              manage && !trashed ? (
                <Button variant="secondary" size="small" onClick={onData}>
                  Change data
                </Button>
              ) : null
            }
          />
        )}
        {onGuests && !trashed && (
          <SettingRow
            label="Guests"
            description="Invite people outside the organization to read or comment on this artifact."
            control={() => (
              <Button variant="secondary" size="small" onClick={onGuests}>
                Manage guests…
              </Button>
            )}
          />
        )}
      </SettingGroup>
      {!owner && groups && groups.length > 0 && (
        <>
          <SettingGroup title="Groups with access">
            {groups.map((g) => (
              <SettingRow
                key={g.id}
                label={g.name}
                description={groupAudience(g) ?? undefined}
                control={() => <span>{roleLabel(g.level)}</span>}
              />
            ))}
          </SettingGroup>
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{ROLE_LEGEND}</p>
        </>
      )}
      {r.checks
        .filter((c) => c.tone !== 'ok')
        .map((c) => (
          <Note key={c.text} tone={c.tone === 'danger' ? 'danger' : 'warn'}>
            {c.text}
          </Note>
        ))}
    </SidePanelSection>
  )
}

export function CommentRulesSection({ api, id, a, editable }: SaveProps & { editable: boolean }) {
  const save = useArtifactSave(api, id, 'Comment settings saved.')
  const open = a.comments_open === true
  const visible = a.comments_visible === true
  if (!editable)
    return (
      <SidePanelSection title="Comments">
        <SettingGroup>
          <SettingRow
            label="Who may comment"
            description="Anyone who can open it, or only Commenters and Editors."
            control={() => <span>{open ? 'Anyone' : 'Commenters and Editors'}</span>}
          />
          <SettingRow
            label="Who sees comments"
            description="Everyone, or each person only their own; Editors see all."
            control={() => <span>{visible ? 'Everyone' : 'Own only'}</span>}
          />
          <SettingRow
            label="Readers can send answers from the page"
            description="If the page has a form, readers confirm each answer and it's saved as a comment."
            control={() => <span>{a.form_responses === true ? 'Yes' : 'No'}</span>}
          />
        </SettingGroup>
      </SidePanelSection>
    )
  return (
    <SidePanelSection title="Comments">
      <SettingGroup>
        <SwitchRow
          label="Anyone who can open it can comment"
          description="When off, only people you made Commenters or Editors can."
          checked={open}
          save={(comments_open) => save({ comments_open })}
        />
        <SwitchRow
          label="Everyone sees all comments"
          description="When off, each person sees only their own. Editors always see all."
          checked={visible}
          save={(comments_visible) => save({ comments_visible })}
        />
        <SwitchRow
          label="Readers can send answers from the page"
          description="If the page has a form, readers confirm each answer and it's saved as a comment."
          checked={a.form_responses === true}
          save={(form_responses) => save({ form_responses })}
        />
      </SettingGroup>
    </SidePanelSection>
  )
}

const NO_AGENT = 'none'

export function LifecycleSection({
  api,
  id,
  a,
  ctx,
  owner,
  lastValidDay = false,
  agentProfiles = true,
}: SaveProps & {
  ctx: SettingsContext
  owner: boolean
  lastValidDay?: boolean
  agentProfiles?: boolean
}) {
  const save = useArtifactSave(api, id, 'Lifecycle settings saved.')
  const [statusKey, setStatusKey] = useState(0)
  const markFinal = useMarkFinal(api, { onCancel: () => setStatusKey((n) => n + 1) })
  const agents = useQuery({
    queryKey: ['artifact-detail', id, 'reminder-agents'],
    queryFn: () => artifactDetailApi(api).reminderAgents(),
    enabled: owner && agentProfiles,
  })
  const assigned = a.expiry_reminder_agent_id ?? null
  const agentItems = [
    { value: NO_AGENT, label: 'Do not send to an agent' },
    ...(agents.data ?? []).map((agent) => ({
      value: agent.id,
      label: agent.name || agent.slug || 'Unnamed agent',
    })),
    ...(assigned && !(agents.data ?? []).some((agent) => agent.id === assigned)
      ? [{ value: assigned, label: ctx.remind_agent_ref || 'Currently selected agent' }]
      : []),
  ]
  const enforced = a.expiry_reminder_enforced === true
  const status = a.status === 'final' ? 'final' : 'draft'
  const withStatus = (body: Record<string, unknown>) => save({ status, ...body })
  return (
    <SidePanelSection
      title="Lifecycle"
      description="Draft is work in progress. Final is the agreed version; readers see a Final badge."
    >
      <div id="lifecycle">
        <SettingGroup>
          <SelectRow
            key={statusKey}
            label="Status"
            value={status}
            items={[
              { value: 'draft', label: 'Draft' },
              { value: 'final', label: 'Final' },
            ]}
            save={async (next) => {
              if (next !== 'final') return save({ status: next })
              markFinal.open([detailTarget(id, a, ctx.reach.who.text)])
            }}
          />
          <TextRow
            label="Valid until"
            description={
              status === 'final'
                ? 'After this date it’s marked out of date. People keep access and live data keeps working.'
                : 'Available once it’s Final. After the date it’s marked out of date.'
            }
            type="date"
            disabled={status !== 'final'}
            value={
              lastValidDay
                ? validUntilDate(a.expires_at)
                : a.expires_at
                  ? String(a.expires_at).slice(0, 10)
                  : ''
            }
            save={(next) => save({ status, expires_at: next || null })}
          />
          <TextRow
            label="Remind before it expires (days)"
            description={
              enforced
                ? 'An admin enforces one reminder lead time for every artifact.'
                : `Days before the date. Leave empty to use ${a.effective_expiry_reminder_days ?? 'the default'}, or 0 for no reminder.`
            }
            inputMode="numeric"
            disabled={enforced}
            placeholder={`Default (${a.effective_expiry_reminder_days ?? '—'})`}
            value={a.expiry_reminder_days == null ? '' : String(a.expiry_reminder_days)}
            validate={(next) => remindDaysBody(next).problem}
            save={(next) => withStatus(remindDaysBody(next).body ?? {})}
          />
          {owner && agentProfiles ? (
            <SelectRow
              label="Also tell an agent"
              description={
                agents.isError
                  ? 'Your agents could not be loaded. Your current choice is kept; reload to try again.'
                  : 'One of your agents gets the reminder too. It runs with the owner’s access.'
              }
              value={assigned ?? NO_AGENT}
              items={agentItems}
              save={(next) =>
                withStatus({ expiry_reminder_agent_id: next === NO_AGENT ? null : next })
              }
            />
          ) : (
            <TextRow
              label="Also tell an agent"
              description={
                owner
                  ? 'One of your agents gets the reminder too. Agent name, for example weekly-reporter.'
                  : 'Only the owner can choose the agent; it runs as the owner.'
              }
              placeholder="weekly-reporter"
              disabled={!owner}
              value={ctx.remind_agent_ref ?? ''}
              save={(next) => withStatus({ expiry_reminder_agent_id: next.trim() || null })}
            />
          )}
          <SwitchRow
            label="Also remind editors"
            checked={a.expiry_remind_editors === true}
            save={(expiry_remind_editors) => withStatus({ expiry_remind_editors })}
          />
        </SettingGroup>
      </div>
      {markFinal.element}
    </SidePanelSection>
  )
}

const opensIn = (brand: string): { value: string; label: string }[] => [
  { value: 'viewer', label: `Inside ${brand}` },
  { value: 'full_page', label: 'Full page' },
]

const PRESENTATION: { value: Presentation; label: string }[] = [
  { value: 'off', label: 'Off' },
  { value: 'available', label: 'Available from the menu' },
  { value: 'start', label: 'Open as a presentation' },
]

function openedAs(id: string, next: string) {
  const standalone = document.documentElement.hasAttribute('data-standalone')
  if ((next === 'full_page') === standalone) {
    toast.success('Reader view saved.')
    return
  }
  const href = `/artifacts/${encodeURIComponent(id)}${next === 'full_page' ? '?standalone=1' : ''}`
  toast.success('Reader view saved.', {
    action: { label: 'Open it that way now', onClick: () => window.location.assign(href) },
  })
}

function ReaderMenuPreview() {
  return (
    <span className="tw:flex tw:flex-col tw:gap-2">
      <span>A menu button in the corner of the document, for readers.</span>
      <span
        aria-hidden
        className="tw:flex tw:w-fit tw:items-center tw:gap-3 tw:rounded-md tw:bg-muted tw:px-2 tw:py-1 tw:text-xs"
      >
        <Menu size={14} />
        <span>Copy link · Comment · Versions · Present</span>
      </span>
    </span>
  )
}

export function ReadersSection({ api, id, a, ctx }: SaveProps & { ctx: SettingsContext }) {
  const brand = useBrand()
  const save = useArtifactSave(api, id, 'Reader view saved.')
  const [saving, setSaving] = useState(false)
  const apply = async (body: Record<string, unknown>, onSaved?: () => void) => {
    setSaving(true)
    try {
      await save(body, onSaved)
    } finally {
      setSaving(false)
    }
  }
  const presentation = presentationOf(a)
  const readerMenu = a.reader_menu !== false
  const hidden = hiddenKeys(ctx)
  const [customizing, setCustomizing] = useState(hidden.length > 0)
  const groups = ctx.reader_menu_items.reduce<Record<string, typeof ctx.reader_menu_items>>(
    (acc, item) => {
      ;(acc[item.group_label] ??= []).push(item)
      return acc
    },
    {},
  )
  const slides = ctx.author_slides
  const presentationHelp =
    slides == null
      ? 'Whether readers can turn this document into slides.'
      : slides > 0
        ? `This document marks ${pluralize(slides, 'slide')} of its own and plays them as written.${presentation !== 'start' ? ' Choose “Open as a presentation” so readers start in it.' : ''}`
        : 'Not built as slides: presentation mode cuts the document into slides itself.'
  return (
    <SidePanelSection title="Reader view" description="What people see when they open it.">
      <SettingGroup>
        <SelectRow
          label="Opens in"
          description={`Full page shows it without the ${brand.full} sidebar, for apps and mockups that need the whole window. People can still comment, share and go back to Artifacts. Applies the next time someone opens it.`}
          layout="stacked"
          value={a.open_as === 'full_page' ? 'full_page' : 'viewer'}
          items={opensIn(brand.full)}
          save={(next) => apply({ open_as: next }, () => openedAs(id, next))}
        />
        <SelectRow
          label="Presentation"
          description={presentationHelp}
          layout="stacked"
          value={presentation}
          items={PRESENTATION}
          save={(next) => apply(readersBody(a, ctx, { presentation: next as Presentation }))}
        />
        <SwitchRow
          label="Show document menu"
          description={<ReaderMenuPreview />}
          checked={readerMenu}
          disabled={saving}
          save={(next) => apply(readersBody(a, ctx, { reader_menu: next }))}
        />
      </SettingGroup>
      {readerMenu && (
        <SettingGroup title="Menu items">
          <SettingRow
            label={
              hidden.length === 0 ? 'All items are shown' : `${hidden.length} hidden from readers`
            }
            description="These shape the published page’s menu. Hiding an item doesn’t block its link, and editors always see every item. On this page, readers keep Comments, Versions, Copy link and Ask."
            control={() => (
              <div className="tw:flex tw:gap-2">
                {hidden.length > 0 && (
                  <Button
                    variant="invisible"
                    size="small"
                    disabled={saving}
                    onClick={() =>
                      void apply(readersBody(a, ctx, { hidden: [] })).catch((e) =>
                        toast.error(humanError(e)),
                      )
                    }
                  >
                    Show all
                  </Button>
                )}
                <Button
                  variant="secondary"
                  size="small"
                  aria-expanded={customizing}
                  onClick={() => setCustomizing((v) => !v)}
                >
                  {customizing ? 'Done' : 'Customize'}
                </Button>
              </div>
            )}
          />
        </SettingGroup>
      )}
      {readerMenu &&
        customizing &&
        Object.entries(groups).map(([group, items]) => (
          <SettingGroup key={group} title={group}>
            {items.map((item) => (
              <SwitchRow
                key={item.key}
                label={item.label}
                description={
                  item.key === 'present' && presentation === 'off'
                    ? 'Unavailable: presentation is off'
                    : (item.hint ?? undefined)
                }
                disabled={!readerMenu || saving}
                checked={!hidden.includes(item.key)}
                save={(on) =>
                  apply(
                    readersBody(a, ctx, {
                      hidden: on ? hidden.filter((k) => k !== item.key) : [...hidden, item.key],
                    }),
                  )
                }
              />
            ))}
          </SettingGroup>
        ))}
    </SidePanelSection>
  )
}

export function ChatSection({
  api,
  id,
  a,
  ctx,
  brand,
}: SaveProps & { ctx: SettingsContext; brand: string }) {
  const save = useArtifactSave(api, id, `Ask ${brand} settings saved.`)
  if (!ctx.chat_switch) return null
  return (
    <SidePanelSection
      title={`Ask ${brand}`}
      description={`A companion chat beside the document. Turning it on adds “Ask ${brand}” to the reader menu and to this page.`}
    >
      <SettingGroup>
        <SwitchRow
          label={`Ask ${brand} on this document`}
          description="Readers can ask questions about the document, side by side with it."
          checked={a.chat_enabled === true}
          save={(chat_enabled) => save({ chat_enabled })}
        />
        <SelectRow
          label="Agent"
          description="Optional. A pinned agent lends only its instructions; each reader chats with their own access. Only agents you own are listed."
          layout="stacked"
          value={a.chat_agent_id || 'none'}
          items={ctx.chat_agent_options.map((o) => ({ value: o.value || 'none', label: o.label }))}
          save={(next) => save({ chat_agent_id: next === 'none' ? null : next })}
        />
        <TextRow
          label="Suggested questions"
          description={`One per line, up to ${ctx.chat_questions_max}, at most ${ctx.chat_question_max_chars} characters each. Readers get them as chips.`}
          multiline
          placeholder="What changed since last quarter?"
          value={(a.chat_suggested_questions ?? []).join('\n')}
          save={(next) => save(questionsBody(next))}
        />
      </SettingGroup>
    </SidePanelSection>
  )
}
