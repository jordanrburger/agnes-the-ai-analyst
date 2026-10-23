import { Button, Checkbox, FormGroup, Label, Select, TextInput, Textarea } from '@keboola/design'
import { useId } from 'react'
import { AppLink, CopyValue, FactList, Note, SidePanelSection } from '../../../patterns'
import type { ArtifactWithSettings, Draft, Presentation, SettingsContext } from './model'

export interface SectionProps {
  draft: Draft
  set: (patch: Partial<Draft>) => void
  editable: boolean
}

const HINT = 'tw:m-0 tw:text-sm tw:text-muted-foreground'

export function ReachSection({
  ctx,
  owner,
  manage,
  trashed,
  isAdmin,
  onShare,
}: {
  ctx: SettingsContext
  owner: boolean
  manage: boolean
  trashed: boolean
  isAdmin: boolean
  onShare: () => void
}) {
  const r = ctx.reach
  const account = isAdmin && r.data.account_id && r.data.account_name ? r.data : null
  return (
    <SidePanelSection title="Who sees what">
      <FactList
        layout="rows"
        wrapLabels
        facts={[
          {
            label: 'Who can open it',
            value: (
              <span className="tw:flex tw:flex-col tw:gap-1">
                <span>{r.who.text}</span>
                {r.who.detail && <span className={HINT}>{r.who.detail}</span>}
                {owner && !trashed && (
                  <span>
                    <Button variant="inline" onClick={onShare}>
                      Change sharing
                    </Button>
                  </span>
                )}
              </span>
            ),
          },
          {
            label: 'Live data',
            value: (
              <span className="tw:flex tw:flex-col tw:gap-1">
                <span>
                  {account ? (
                    <AppLink
                      href={`/admin/users/${encodeURIComponent(account.account_id!)}`}
                      target="_blank"
                      rel="noopener noreferrer"
                    >
                      {r.data.text}
                    </AppLink>
                  ) : (
                    r.data.text
                  )}
                </span>
                {manage && !trashed && (
                  <span>
                    <AppLink href="#pd-data">Change data</AppLink>
                  </span>
                )}
              </span>
            ),
          },
        ]}
      />
      {r.checks
        .filter((c) => c.tone !== 'ok')
        .map((c) => (
          <Note key={c.text} tone={c.tone === 'danger' ? 'danger' : 'warn'}>
            {c.text}
          </Note>
        ))}
      {r.checks
        .filter((c) => c.tone === 'ok')
        .map((c) => (
          <p key={c.text} className={HINT}>
            {c.text}
          </p>
        ))}
      {r.password_badge && <p className={HINT}>{r.password_badge}</p>}
      {r.password_inert_note && <p className={HINT}>{r.password_inert_note}</p>}
    </SidePanelSection>
  )
}

function CheckField({
  checked,
  disabled,
  onChange,
  label,
  hint,
}: {
  checked: boolean
  disabled?: boolean
  onChange: (on: boolean) => void
  label: string
  hint?: string
}) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-1">
      <Checkbox checked={checked} disabled={disabled} onCheckedChange={(v) => onChange(v === true)}>
        {label}
      </Checkbox>
      {hint && <p className={`${HINT} tw:pl-6`}>{hint}</p>}
    </div>
  )
}

export function CommentRulesSection({ draft, set, editable }: SectionProps) {
  if (!editable)
    return (
      <SidePanelSection title="Comments">
        <p className={HINT}>
          {draft.comments_open
            ? 'Anyone who can open it may comment.'
            : 'Only Commenters and Editors may comment.'}{' '}
          {draft.comments_visible
            ? 'Comments are visible to everyone who can open it.'
            : 'Each person sees only their own comments; Editors see all.'}
        </p>
      </SidePanelSection>
    )
  return (
    <SidePanelSection title="Comments" description="Who may comment, and who sees the comments.">
      <CheckField
        checked={draft.comments_open}
        onChange={(comments_open) => set({ comments_open })}
        label="Anyone who can open it may comment"
        hint="Off: only Commenters and Editors may comment."
      />
      <CheckField
        checked={draft.comments_visible}
        onChange={(comments_visible) => set({ comments_visible })}
        label="Comments are visible to everyone who can open it"
        hint="Off: each person sees only their own comments; Editors see all."
      />
      <CheckField
        checked={draft.form_responses}
        onChange={(form_responses) => set({ form_responses })}
        label="The document may ask readers to send answers"
        hint="On: the document can offer a send button; the reader confirms every answer, which is stored as a comment."
      />
    </SidePanelSection>
  )
}

export function LinksSection({ a }: { a: ArtifactWithSettings }) {
  if (!a.url) return null
  const links = [
    { label: 'Reader', value: a.url },
    { label: 'Review', value: a.review_url },
    { label: 'Presentation', value: `${a.url}#present` },
    { label: 'Raw', value: a.raw_url },
  ].filter((l): l is { label: string; value: string } => !!l.value)
  return (
    <SidePanelSection
      title="Links to share"
      description="Where this artifact can be opened: reader, review, presentation, raw."
    >
      {links.map((l) => (
        <CopyValue key={l.label} label={l.label} value={l.value} />
      ))}
    </SidePanelSection>
  )
}

export function LifecycleSection({
  draft,
  set,
  a,
  owner,
}: SectionProps & { a: ArtifactWithSettings; owner: boolean }) {
  const ids = { status: useId(), expires: useId(), days: useId(), agent: useId() }
  const enforced = a.expiry_reminder_enforced === true
  return (
    <SidePanelSection
      title="Lifecycle"
      description="Draft is work in progress you can still change. Final is the finished, agreed version; readers see a Final badge."
    >
      <div id="lifecycle" className="tw:flex tw:flex-wrap tw:gap-3">
        <FormGroup>
          <Label htmlFor={ids.status}>Status</Label>
          <Select
            id={ids.status}
            items={[
              { value: 'draft', label: 'Draft' },
              { value: 'final', label: 'Final' },
            ]}
            value={draft.status}
            onValueChange={(status) => set({ status: status as Draft['status'] })}
          />
        </FormGroup>
        <FormGroup>
          <Label htmlFor={ids.expires}>Valid until</Label>
          <TextInput
            id={ids.expires}
            type="date"
            disabled={draft.status !== 'final'}
            value={draft.expires}
            onValueChange={(expires) => set({ expires })}
          />
        </FormGroup>
      </div>
      <FormGroup>
        <Label htmlFor={ids.days}>Remind before expiry (days)</Label>
        <TextInput
          id={ids.days}
          inputMode="numeric"
          disabled={enforced}
          placeholder={`Default (${a.effective_expiry_reminder_days ?? '—'})`}
          value={draft.remind_days}
          onValueChange={(remind_days) => set({ remind_days })}
        />
        <FormGroup.Help>
          {enforced
            ? 'An admin enforces one reminder lead time for every artifact.'
            : '0 turns reminders off; leave blank for the instance default.'}
        </FormGroup.Help>
      </FormGroup>
      <FormGroup>
        <Label htmlFor={ids.agent}>Send to agent</Label>
        <TextInput
          id={ids.agent}
          placeholder="Agent slug (optional)"
          disabled={!owner}
          value={draft.remind_agent}
          onValueChange={(remind_agent) => set({ remind_agent })}
        />
        {!owner && (
          <FormGroup.Help>
            Only the owner can choose the agent — it runs as the owner.
          </FormGroup.Help>
        )}
      </FormGroup>
      <CheckField
        checked={draft.remind_editors}
        onChange={(remind_editors) => set({ remind_editors })}
        label="Also remind editors"
      />
      <p className={HINT}>
        Expiry marks the content as out of date; it does not remove access or stop live data.
      </p>
    </SidePanelSection>
  )
}

const PRESENTATION: { value: Presentation; label: string }[] = [
  { value: 'off', label: 'Off' },
  { value: 'available', label: 'Available from the menu' },
  { value: 'start', label: 'Open as a presentation' },
]

export function ReadersSection({ draft, set, ctx }: SectionProps & { ctx: SettingsContext }) {
  const presentationId = useId()
  const groups = ctx.reader_menu_items.reduce<Record<string, typeof ctx.reader_menu_items>>(
    (acc, item) => {
      ;(acc[item.group_label] ??= []).push(item)
      return acc
    },
    {},
  )
  const slides = ctx.author_slides
  return (
    <SidePanelSection
      title="For readers"
      description="What a reader sees when they open this document: whether it plays as slides, whether the document menu shows, and which shortcuts it offers."
    >
      {slides != null && (
        <p className={HINT}>
          {slides > 0
            ? `Slides by the author: this document marks ${slides} slide${slides === 1 ? '' : 's'} of its own; presentation mode plays them exactly as written.${draft.presentation !== 'start' ? ' Choose “Open as a presentation” so readers start in it.' : ''}`
            : 'Not built as slides: presentation mode cuts the document into slides itself.'}
        </p>
      )}
      <FormGroup>
        <Label htmlFor={presentationId}>Presentation</Label>
        <Select
          id={presentationId}
          items={PRESENTATION}
          value={draft.presentation}
          onValueChange={(presentation) => set({ presentation: presentation as Presentation })}
        />
        <FormGroup.Help>
          Whether readers can turn this document into a slide presentation.
        </FormGroup.Help>
      </FormGroup>
      <CheckField
        checked={draft.reader_menu}
        onChange={(reader_menu) => set({ reader_menu })}
        label="Show document menu"
        hint="A small menu on the document: copy link, comment, versions, present and more."
      />
      <div className="tw:flex tw:flex-col tw:gap-2" role="group" aria-label="Menu shortcuts">
        <div className="tw:flex tw:items-center tw:gap-2">
          <span className="tw:text-sm tw:font-medium">Menu shortcuts</span>
          <Button
            variant="inline"
            disabled={!draft.reader_menu || draft.hidden.length === 0}
            onClick={() => set({ hidden: [] })}
          >
            Show all
          </Button>
        </div>
        {Object.entries(groups).map(([group, items]) => (
          <div key={group} className="tw:flex tw:flex-col tw:gap-1">
            <span className={HINT}>{group}</span>
            {items.map((item) => (
              <CheckField
                key={item.key}
                disabled={!draft.reader_menu}
                checked={!draft.hidden.includes(item.key)}
                onChange={(on) =>
                  set({
                    hidden: on
                      ? draft.hidden.filter((k) => k !== item.key)
                      : [...draft.hidden, item.key],
                  })
                }
                label={item.label}
                hint={
                  item.key === 'present' && draft.presentation === 'off'
                    ? 'Unavailable: presentation is off'
                    : (item.hint ?? undefined)
                }
              />
            ))}
          </div>
        ))}
        <p className={HINT}>
          In Agnes, readers also lose Copy link (with the review, presentation and raw links),
          Comment, Present, Version history and Ask; editors always see all of them. Hiding a
          shortcut does not restrict access through its URL.
        </p>
      </div>
    </SidePanelSection>
  )
}

export function ChatSection({ draft, set, ctx }: SectionProps & { ctx: SettingsContext }) {
  const agentId = useId()
  const questionsId = useId()
  if (!ctx.chat_switch) return null
  return (
    <SidePanelSection
      title="Ask Agnes"
      description="A companion chat beside the document, grounded in what the reader sees. Turning it on adds “Ask Agnes” to the reader menu and to this page."
    >
      <CheckField
        checked={draft.chat_enabled}
        onChange={(chat_enabled) => set({ chat_enabled })}
        label="Ask Agnes on this document"
        hint="Readers can ask questions about the document, side by side with it."
      />
      <FormGroup>
        <Label htmlFor={agentId}>Agent</Label>
        <Select
          id={agentId}
          items={ctx.chat_agent_options.map((o) => ({ value: o.value || 'none', label: o.label }))}
          value={draft.chat_agent || 'none'}
          onValueChange={(v) => set({ chat_agent: v === 'none' ? '' : v })}
        />
        <FormGroup.Help>
          Optional. A pinned agent lends only its instructions — each reader chats with their own
          access, never the agent owner’s. Only agents you own are listed.
        </FormGroup.Help>
      </FormGroup>
      <FormGroup>
        <Label htmlFor={questionsId}>Suggested questions</Label>
        <Textarea
          id={questionsId}
          minRows={4}
          placeholder="What changed since last quarter?"
          value={draft.chat_questions}
          onValueChange={(chat_questions) => set({ chat_questions })}
        />
        <FormGroup.Help>
          One question per line, up to {ctx.chat_questions_max}, at most{' '}
          {ctx.chat_question_max_chars} characters each. Readers get them as chips.
        </FormGroup.Help>
      </FormGroup>
    </SidePanelSection>
  )
}
