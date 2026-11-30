import { Button, Label, Textarea } from '@keboola/design'
import { BanIcon, HourglassIcon } from '@keboola/design/icons'
import { PickTemplate } from './paneStates'
import { Fragment, useId, useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import {
  AppLink,
  FacetChips,
  FacetFilter,
  FactList,
  ListSearch,
  OverflowMenu,
  QUICK_FILTER_THRESHOLD,
  LoadFailed,
  StateView,
  useFacetMenu,
  type FacetSelection,
} from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { DialogShell } from '../../patterns/DialogShell'
import { ListRow } from '../../patterns/ListRow'
import { appliedCount } from '../../patterns/facets'
import { BLANK_AGENT_HREF } from './AgentsWelcome'
import type { AgentsListApi } from './api'
import { writeBuilderBrief } from './builderBrief'
import {
  ownerFacts,
  ownerMenu,
  TemplatePreview,
  useTemplateDetail,
  type TemplateOwnerActions,
} from './TemplateDetail'
import { pickedCategory, shownSections, templateFacets } from './TemplatesList'
import {
  allTemplates,
  categoriesIn,
  inViewOrder,
  matchesTemplate,
  sectionTitle,
  suggestedSections,
  templateByline,
  templateHref,
  templateRowMeta,
  templateShareMarker,
  TEMPLATES_VIEW_HREF,
  type AgentTemplateDetail,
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
  all?: boolean
  linked?: AgentTemplateDetail
  categoryOrder?: readonly string[]
  owner?: TemplateOwnerActions
  onUseTemplate?: (template: AgentTemplateItem) => void
  using?: boolean
}

function TemplateDetailBody({
  entry,
  brand,
  client,
  withHead,
  owner,
}: {
  entry: Entry
  brand: string
  client: Pick<AgentsListApi, 'template'>
  withHead: boolean
  owner?: TemplateOwnerActions
}) {
  const detail = useTemplateDetail(client, entry.template.id)
  const byline = templateByline(entry.template, entry.section, brand)
  const t = detail.data
  const menu = t && owner ? ownerMenu(t, owner) : []
  const facts = t && owner ? ownerFacts(t, owner) : []
  const manage =
    t && owner && t.section === 'mine' ? (
      <div className="agents-gallery__manage">
        {owner.onEdit ? (
          <Button variant="secondary" size="small" onClick={() => owner.onEdit?.(t)}>
            Edit template
          </Button>
        ) : null}
        {menu.length > 0 ? (
          <OverflowMenu label={`More actions for ${t.name}`} items={menu} />
        ) : null}
      </div>
    ) : null
  return (
    <div className="agents-gallery__detail-body">
      {withHead && manage ? (
        <div className="agents-gallery__detail-head" data-manage="">
          <div className="agents-gallery__detail-title">
            <h3>{entry.template.name}</h3>
            {byline ? <p className="agents-gallery__meta">{byline}</p> : null}
          </div>
          {manage}
        </div>
      ) : withHead ? (
        <div className="agents-gallery__detail-head">
          <h3>{entry.template.name}</h3>
          {byline ? <p className="agents-gallery__meta">{byline}</p> : null}
        </div>
      ) : manage ? (
        <div className="agents-gallery__detail-head" data-manage="">
          {byline ? <p className="agents-gallery__meta">{byline}</p> : <span />}
          {manage}
        </div>
      ) : byline ? (
        <p className="agents-gallery__meta">{byline}</p>
      ) : null}
      {entry.template.description ? (
        <p className="agents-gallery__lead">{entry.template.description}</p>
      ) : null}
      {facts.length > 0 ? <FactList facts={facts} layout="columns" label="Sharing" /> : null}
      {detail.data ? (
        <TemplatePreview template={detail.data} compact={!withHead} />
      ) : detail.isError ? (
        <LoadFailed what="this template" query={detail} />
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
  all = false,
  linked,
  categoryOrder = [],
  owner,
  onUseTemplate,
  using = false,
}: NewAgentGalleryProps) {
  const briefId = useId()
  const hintId = useId()
  const [brief, setBrief] = useState('')
  const [term, setTerm] = useState('')
  const [selection, setSelection] = useState<FacetSelection>({})
  const [wasOpen, setWasOpen] = useState(open)
  if (open !== wasOpen) {
    setWasOpen(open)
    if (open) {
      setTerm('')
      setSelection({})
    }
  }
  const categoryMenu = useFacetMenu()
  const rowRefs = useRef(new Map<string, HTMLButtonElement | null>())
  const total = sections.reduce((n, s) => n + s.templates.length, 0)
  const categories = all ? categoriesIn(sections, categoryOrder) : []
  const facets = templateFacets(categories)
  const picked = pickedCategory(selection)
  const searching = term.trim() !== '' || picked.length > 0
  const shown = all
    ? shownSections(sections, term, picked)
    : searching
      ? inViewOrder(sections)
          .map((s) => ({ ...s, templates: s.templates.filter((t) => matchesTemplate(t, term)) }))
          .filter((s) => s.templates.length > 0)
      : suggestedSections(sections)
  const entries: Entry[] = shown.flatMap((s) =>
    s.templates.map((template) => ({ template, section: s.key })),
  )
  const chosen =
    entries.find((e) => entryId(e) === value) ??
    (linked && linked.id === value ? { template: linked, section: linked.section } : null)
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
      owner={owner}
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
          <StateView state="empty" message="No templates yet. Start blank, or describe the job." />
        ) : null}
        {searching && shown.length === 0 ? (
          <StateView
            state="nothing_found"
            message={
              term.trim()
                ? `No templates match “${term.trim()}”.`
                : 'No templates in this category.'
            }
            action={
              <Button
                type="button"
                variant="secondary"
                onClick={() => {
                  setTerm('')
                  setSelection({})
                }}
              >
                {picked.length > 0 ? 'Clear filters' : 'Clear search'}
              </Button>
            }
          />
        ) : null}
      </div>
    )

  const primary = !chosen ? null : onUseTemplate ? (
    <Button
      type="button"
      disabledReason={using ? 'Creating the agent…' : undefined}
      onClick={() => onUseTemplate(chosen.template)}
    >
      {using ? 'Creating…' : 'Use template'}
    </Button>
  ) : (
    <Button asChild>
      <AppLink href={templateHref(chosen.template)}>Use template</AppLink>
    </Button>
  )

  return (
    <DialogShell
      open={open}
      size="large"
      title="New agent"
      onDismiss={onCancel}
      actions={
        <>
          {all ? null : (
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
          )}
          <Button type="button" variant="invisible" onClick={onCancel}>
            Cancel
          </Button>
          {onUseTemplate ? null : (
            <Button asChild variant="secondary">
              <AppLink href={BLANK_AGENT_HREF}>Start blank</AppLink>
            </Button>
          )}
          {primary}
        </>
      }
    >
      <div className="agents-gallery">
        {onUseTemplate ? null : (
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
              <Button
                type="submit"
                variant="secondary"
                disabledReason={brief.trim() ? undefined : 'Describe the job first.'}
              >
                Build it
              </Button>
            </div>
          </form>
        )}
        <h3 className="agents-gallery__label">
          {onUseTemplate ? 'Start from a template' : 'Or start from a template'}
        </h3>
        {state === 'ready' && categories.length <= 1 && total > QUICK_FILTER_THRESHOLD ? (
          <ListSearch
            count={total}
            noun={{ one: 'template', other: 'templates' }}
            value={term}
            onChange={setTerm}
          />
        ) : null}
        {state === 'ready' && categories.length > 1 ? (
          <div className="agents-gallery__tools">
            {total > QUICK_FILTER_THRESHOLD ? (
              <ListSearch
                count={total}
                noun={{ one: 'template', other: 'templates' }}
                value={term}
                onChange={setTerm}
              />
            ) : null}
            {categories.length > 1 ? (
              <FacetFilter
                label="Filter templates"
                facets={facets}
                rows={allTemplates(sections)}
                selection={selection}
                onChange={setSelection}
                menu={categoryMenu}
                counts
              />
            ) : null}
          </div>
        ) : null}
        {appliedCount(selection) > 0 ? (
          <FacetChips
            facets={facets}
            selection={selection}
            onChange={setSelection}
            onEdit={(key) => categoryMenu.openAt(key)}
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
              {chosen ? detail(chosen, true) : <PickTemplate />}
            </div>
          )}
        </div>
      </div>
    </DialogShell>
  )
}
