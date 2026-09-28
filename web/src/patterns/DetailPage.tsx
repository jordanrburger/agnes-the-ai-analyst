import type { ReactNode } from 'react'
import { ApiError } from '../api/errors'
import type { QueryLike } from './IndexPage'
import { PageHeader, type PageHeaderProps } from './PageHeader'

export interface DetailSection {
  id: string
  title: string
  meta?: ReactNode
  actions?: ReactNode
  body: ReactNode
  footer?: ReactNode
}

export interface DetailPageProps<T> {
  query: QueryLike<T>
  header: (entity: T) => PageHeaderProps
  notes?: (entity: T) => ReactNode // zero or more <Note>
  sections: (entity: T) => DetailSection[] // main column
  aside?: (entity: T) => DetailSection[] // facts column
  loading: ReactNode
  failed?: ReactNode
  notFound: ReactNode // shown when query.error is ApiError with status 404
  children?: ReactNode
}

function isNotFound(error: unknown): boolean {
  return error instanceof ApiError && error.status === 404
}

// The card LOOK of `section_card.css`'s `.dsec` (surface, border, radius,
// head/body split) without its collapsible `<details>`/`<summary>`
// behaviour: `DetailSection` carries no open/closed state, so there is
// nothing for a disclosure to toggle, and `.dsec-head`/`.dsec-sub`/
// `.dsec-body` render fine on a plain `<div>` — only the summary-specific
// hover/chevron-rotation rules key off the real element, and this pattern
// uses neither. That also sidesteps `.dsec`'s own "stop the click from
// reaching the disclosure" rule for a head action (`_profile_tokens.html`):
// `DetailSection.actions` is very often a plain navigating `<a href>` (every
// verb on the data-package-detail page is a link), and `preventDefault()`
// there would cancel the navigation along with the toggle it was guarding
// against — a problem that only exists if the head can toggle in the first
// place.
function Section({ section }: { section: DetailSection }) {
  return (
    <div className="dsec" id={section.id}>
      <div className="dsec-head">
        <div className="dsec-grow">
          <h3>{section.title}</h3>
          {section.meta && <div className="dsec-sub">{section.meta}</div>}
        </div>
        {section.actions && <div className="dsec-actions">{section.actions}</div>}
      </div>
      <div className="dsec-body">
        {section.body}
        {section.footer && <p className="detail-page__section-footer">{section.footer}</p>}
      </div>
    </div>
  )
}

/** The detail archetype: a page header, zero or more warning/info notes, a
    main column of sections and an optional facts column — the
    knowledge-digests pilot's (`IndexPage`) sibling for one entity rather
    than a list. `loading`/`notFound`/`failed` are the caller's own nodes
    (each usually a `StateView`), because only the caller knows what to say
    about ITS entity; `DetailPage` only decides which of the three applies,
    from `query` alone. */
export function DetailPage<T>({
  query,
  header,
  notes,
  sections,
  aside,
  loading,
  failed,
  notFound,
  children,
}: DetailPageProps<T>) {
  if (query.isPending) return <>{loading}</>
  if (query.isError) {
    if (isNotFound(query.error)) return <>{notFound}</>
    return failed !== undefined ? <>{failed}</> : null
  }
  const entity = query.data as T
  const asideSections = aside?.(entity) ?? []
  return (
    <>
      <div className="detail-page">
        <PageHeader {...header(entity)} />
        {notes?.(entity)}
        <div className="detail-page__cols">
          <div className="detail-page__main">
            {sections(entity).map((s) => (
              <Section key={s.id} section={s} />
            ))}
          </div>
          {asideSections.length > 0 && (
            <div className="detail-page__aside">
              {asideSections.map((s) => (
                <Section key={s.id} section={s} />
              ))}
            </div>
          )}
        </div>
      </div>
      {children}
    </>
  )
}
