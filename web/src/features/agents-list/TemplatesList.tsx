import { Button } from '@keboola/design'
import type { MouseEvent } from 'react'
import { AppLink, StateView, type FacetSelection } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { useLookNext } from '../../patterns/look'
import { ResourceName } from '../../patterns/ResourceName'
import { SHARING_LABEL } from '../../patterns/sharing'
import { ShareMark } from './AgentRow'
import type { Facet } from '../../patterns/facets'
import {
  inViewOrder,
  matchesTemplate,
  sectionTitle,
  sharingWords,
  templatePageHref,
  templateRowMeta,
  templateShareMarker,
  type AgentTemplateItem,
  type AgentTemplateSection,
} from './templateModel'

const plainClick = (e: MouseEvent) =>
  !(e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0)

export const templateListHref = templatePageHref

export const TEMPLATE_CATEGORY = 'category'

export function templateFacets(order: readonly string[]): Facet<AgentTemplateItem>[] {
  return [
    {
      key: TEMPLATE_CATEGORY,
      label: 'Category',
      values: (t) => (t.category ? [t.category] : []),
      order,
    },
  ]
}

export function pickedCategory(selection: FacetSelection): string[] {
  return [...(selection[TEMPLATE_CATEGORY] ?? [])]
}

export function shownSections(
  sections: AgentTemplateSection[],
  term: string,
  categories: readonly string[],
): AgentTemplateSection[] {
  return inViewOrder(sections)
    .map((s) => ({
      ...s,
      templates: s.templates.filter(
        (t) =>
          matchesTemplate(t, term) &&
          (categories.length === 0 || Boolean(t.category && categories.includes(t.category))),
      ),
    }))
    .filter((s) => s.templates.length > 0)
}

export function ownTemplateState(t: AgentTemplateItem): string {
  if (templateShareMarker(t) && t.access === 'in_review') return SHARING_LABEL.private
  return sharingWords(t)
}

export function TemplatesList({
  sections,
  state,
  onRetry,
  brand,
  term,
  categories,
  openId,
  onOpen,
  onClearSearch,
}: {
  sections: AgentTemplateSection[]
  state: 'loading' | 'failed' | 'ready'
  onRetry: () => void
  brand: string
  term: string
  categories: readonly string[]
  openId: string | undefined
  onOpen: (template: AgentTemplateItem) => void
  onClearSearch: () => void
}) {
  const lookNext = useLookNext()
  if (state === 'loading') return <StateView state="loading" message="Loading templates…" />
  if (state === 'failed')
    return (
      <StateView
        state="failed"
        message="Could not load templates."
        action={
          <Button type="button" variant="secondary" onClick={onRetry}>
            Retry
          </Button>
        }
      />
    )
  const shown = shownSections(sections, term, categories)
  const focusId = openId ?? shown[0]?.templates[0]?.id
  if (shown.length === 0)
    return (
      <StateView
        state="nothing_found"
        message={
          term.trim()
            ? `No templates match “${term.trim()}”. Try fewer or different words.`
            : 'No templates in this category.'
        }
        action={
          <Button type="button" variant="secondary" onClick={onClearSearch}>
            {term.trim() ? 'Clear search' : 'Show all templates'}
          </Button>
        }
      />
    )
  return (
    <>
      {shown.map((section) => (
        <section
          key={section.key}
          className="agents-split__group"
          aria-label={sectionTitle(section.key, brand)}
        >
          <h2 className="agents-split__group-title">{sectionTitle(section.key, brand)}</h2>
          {section.templates.map((t) => {
            const meta = section.key === 'mine' ? null : templateRowMeta(t, section.key)
            const share = templateShareMarker(t)
            return (
              <AppLink
                key={t.id}
                href={templateListHref(t.id)}
                className="agents-row"
                aria-current={t.id === openId ? 'true' : undefined}
                tabIndex={t.id === focusId ? 0 : -1}
                data-agent-row={t.id}
                data-template-row={t.id}
                data-two-line={t.description ? true : undefined}
                title={t.description ?? undefined}
                onClick={(e) => {
                  if (!plainClick(e)) return
                  e.preventDefault()
                  onOpen(t)
                }}
              >
                <AgentAvatar seed={t.id} size={lookNext ? 40 : 28} flat look={t.avatar} />
                <span className="agents-row__text">
                  <ResourceName title={t.name} meta={t.description ?? undefined} />
                </span>
                {share ? <ShareMark share={share} /> : null}
                {section.key === 'mine' ? (
                  <span className="agents-row__end agents-template__access">
                    {ownTemplateState(t)}
                  </span>
                ) : meta ? (
                  <span className="agents-row__end agents-template__access">{meta}</span>
                ) : null}
              </AppLink>
            )
          })}
        </section>
      ))}
    </>
  )
}
