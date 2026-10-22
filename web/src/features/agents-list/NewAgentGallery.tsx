import { Button, Label, Textarea } from '@keboola/design'
import { BanIcon, HourglassIcon } from '@keboola/design/icons'
import { Fragment, useId, useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import { AppLink, ListSearch, QUICK_FILTER_THRESHOLD, StateView } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { DialogShell } from '../../patterns/DialogShell'
import { ListRow } from '../../patterns/ListRow'
import { BLANK_AGENT_HREF } from './AgentsWelcome'
import type { AgentsListApi } from './api'
import { writeBuilderBrief } from './builderBrief'
import { TemplatePreview, useTemplateDetail } from './TemplateDetail'
import {
  inViewOrder,
  matchesTemplate,
  sectionTitle,
  suggestedSections,
  templateByline,
  templateHref,
  templateRowMeta,
  templateShareMarker,
  TEMPLATES_VIEW_HREF,
  type AgentTemplateItem,
  type AgentTemplateSection,
  type TemplateSectionKey,
} from './templateModel'

interface Entry {
  template: AgentTemplateItem
  section: TemplateSectionKey
}

const entryId = (entry: Entry) => entry.template.id

function rowNote(entry: Entry, shareLabel: string | null): string | undefined {
  const meta = templateRowMeta(entry.template, entry.section)
  if (!shareLabel) return meta ?? undefined
  return meta && meta !== 'You' ? `${shareLabel} · ${meta}` : shareLabel
}

export interface NewAgentGalleryProps {
  open: boolean
  brand: string
  client: Pick<AgentsListApi, 'template'>
  sections: AgentTemplateSection[]
  state: 'loading' | 'failed' | 'ready'
  onRetry: () => void
  value: string | null
  onChange: (value: string | null) => void
  onCancel: () => void
  onBrowse: () => void
  narrow: boolean
}

function TemplateDetailBody({
  entry,
  brand,
  client,
  withHead,
}: {
  entry: Entry
  brand: string
  client: Pick<AgentsListApi, 'template'>
  withHead: boolean
}) {
  const detail = useTemplateDetail(client, entry.template.id)
  const byline = templateByline(entry.template, entry.section, brand)
  return (
    <div className="agents-gallery__detail-body">
      {withHead ? (
        <div className="agents-gallery__detail-head">
          <h3>{entry.template.name}</h3>
          {byline ? <p className="agents-gallery__meta">{byline}</p> : null}
        </div>
      ) : byline ? (
        <p className="agents-gallery__meta">{byline}</p>
      ) : null}
      {entry.template.description ? (
        <p className="agents-gallery__lead">{entry.template.description}</p>
      ) : null}
      {detail.data ? (
        <TemplatePreview template={detail.data} compact={!withHead} />
      ) : detail.isError ? (
        <p className="agents-gallery__empty">Could not load the rest of this template.</p>
      ) : (
        <StateView state="loading" message="Loading the template…" />
      )}
    </div>
  )
}

export function NewAgentGallery({
  open,
  brand,
  client,
  sections,
  state,
  onRetry,
  value,
  onChange,
  onCancel,
  onBrowse,
  narrow,
}: NewAgentGalleryProps) {
  const briefId = useId()
  const hintId = useId()
  const [brief, setBrief] = useState('')
  const [term, setTerm] = useState('')
  const rowRefs = useRef(new Map<string, HTMLButtonElement | null>())
  const total = sections.reduce((n, s) => n + s.templates.length, 0)
  const searching = term.trim() !== ''
  const shown = searching
    ? inViewOrder(sections)
        .map((s) => ({ ...s, templates: s.templates.filter((t) => matchesTemplate(t, term)) }))
        .filter((s) => s.templates.length > 0)
    : suggestedSections(sections)
  const entries: Entry[] = shown.flatMap((s) =>
    s.templates.map((template) => ({ template, section: s.key })),
  )
  const chosen = entries.find((e) => entryId(e) === value) ?? null
  const tabStop = chosen ? entryId(chosen) : entries[0] ? entryId(entries[0]) : null

  const draft = (e: FormEvent) => {
    e.preventDefault()
    if (!brief.trim()) return
    writeBuilderBrief(brief)
    window.location.assign(BLANK_AGENT_HREF)
  }

  const move = (event: KeyboardEvent, index: number) => {
    const last = entries.length - 1
    const target: Record<string, number> = {
      ArrowDown: index === last ? 0 : index + 1,
      ArrowUp: index === 0 ? last : index - 1,
      Home: 0,
      End: last,
    }
    const next = target[event.key]
    const entry = next === undefined ? undefined : entries[next]
    if (!entry) return
    event.preventDefault()
    onChange(entryId(entry))
    rowRefs.current.get(entryId(entry))?.focus()
  }

  const detail = (entry: Entry, withHead: boolean) => (
    <TemplateDetailBody
      key={entry.template.id}
      entry={entry}
      brand={brand}
      client={client}
      withHead={withHead}
    />
  )

  const row = (entry: Entry, index: number) => {
    const id = entryId(entry)
    const selected = chosen !== null && entryId(chosen) === id
    const common = {
      ref: (el: HTMLButtonElement | null) => {
        rowRefs.current.set(id, el)
      },
      role: 'option',
      selected,
      tabIndex: id === tabStop ? 0 : -1,
      onClick: () => onChange(id),
      onKeyDown: (event: KeyboardEvent) => move(event, index),
      clamp: 1,
    } as const
    const share = templateShareMarker(entry.template)
    return (
      <Fragment key={id}>
        <ListRow
          {...common}
          mark={
            <AgentAvatar seed={entry.template.id} size={28} flat look={entry.template.avatar} />
          }
          title={entry.template.name}
          sub={entry.template.description ?? undefined}
          note={rowNote(entry, share?.label ?? null)}
          noteMark={
            share ? (
              share.tone === 'declined' ? (
                <BanIcon aria-hidden size={12} />
              ) : (
                <HourglassIcon aria-hidden size={12} />
              )
            ) : undefined
          }
          noteTone={share?.tone === 'declined' ? 'danger' : undefined}
        />
        {narrow && selected ? (
          <div className="agents-gallery__inline">{detail(entry, false)}</div>
        ) : null}
      </Fragment>
    )
  }

  let index = 0
  const list =
    state === 'loading' ? (
      <StateView state="loading" message="Loading templates…" />
    ) : state === 'failed' ? (
      <StateView
        state="failed"
        message="Could not load templates."
        action={
          <Button type="button" variant="secondary" onClick={onRetry}>
            Retry
          </Button>
        }
      />
    ) : (
      <div role="listbox" aria-label="Templates" className="agents-gallery__list">
        {shown.map((section) => (
          <section
            key={section.key}
            role="group"
            aria-label={sectionTitle(section.key, brand)}
            className="agents-gallery__group"
          >
            <h4 className="agents-gallery__group-title" aria-hidden>
              {sectionTitle(section.key, brand)}
            </h4>
            {section.templates.map((template) => row({ template, section: section.key }, index++))}
          </section>
        ))}
        {!searching && entries.length === 0 ? (
          <p className="agents-gallery__empty">
            No templates yet. Start blank, or describe the job.
          </p>
        ) : null}
        {searching && shown.length === 0 ? (
          <StateView
            state="nothing_found"
            message={`No templates match “${term.trim()}”.`}
            action={
              <Button type="button" variant="secondary" onClick={() => setTerm('')}>
                Clear search
              </Button>
            }
          />
        ) : null}
      </div>
    )

  const primary = chosen ? (
    <Button asChild>
      <AppLink href={templateHref(chosen.template)}>Use template</AppLink>
    </Button>
  ) : null

  return (
    <DialogShell
      open={open}
      size="large"
      title="New agent"
      onDismiss={onCancel}
      actions={
        <>
          <Button asChild variant="invisible" className="agents-gallery__browse">
            <AppLink
              href={TEMPLATES_VIEW_HREF}
              onClick={(e) => {
                if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return
                e.preventDefault()
                onBrowse()
              }}
            >
              {total > 0 ? `Browse all templates (${total})` : 'Browse all templates'}
            </AppLink>
          </Button>
          <Button type="button" variant="invisible" onClick={onCancel}>
            Cancel
          </Button>
          <Button asChild variant="secondary">
            <AppLink href={BLANK_AGENT_HREF}>Start blank</AppLink>
          </Button>
          {primary}
        </>
      }
    >
      <div className="agents-gallery">
        <form className="agents-gallery__ask" onSubmit={draft}>
          <Label htmlFor={briefId} className="agents-gallery__label">
            Describe the job
          </Label>
          <Textarea
            id={briefId}
            aria-describedby={hintId}
            minRows={2}
            maxRows={4}
            value={brief}
            maxLength={2000}
            placeholder="“Every Monday, list deals with stale close dates”"
            onValueChange={setBrief}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault()
                e.currentTarget.form?.requestSubmit()
              }
            }}
          />
          <div className="agents-gallery__ask-foot">
            <p id={hintId} className="agents-gallery__hint">
              {brand} drafts the instructions and settings for you to review.
            </p>
            <Button type="submit" variant="secondary" disabled={!brief.trim()}>
              Build it
            </Button>
          </div>
        </form>
        <h3 className="agents-gallery__label">Or start from a template</h3>
        {state === 'ready' && total > QUICK_FILTER_THRESHOLD ? (
          <ListSearch
            count={total}
            noun={{ one: 'template', other: 'templates' }}
            value={term}
            onChange={setTerm}
          />
        ) : null}
        <div className="agents-gallery__split">
          {list}
          {narrow ? null : (
            <div
              className="agents-gallery__detail"
              data-empty={chosen ? undefined : ''}
              aria-live="polite"
            >
              {chosen ? (
                detail(chosen, true)
              ) : (
                <p className="agents-gallery__empty">
                  Pick a template to see its instructions, greeting and suggested schedule.
                </p>
              )}
            </div>
          )}
        </div>
      </div>
    </DialogShell>
  )
}
