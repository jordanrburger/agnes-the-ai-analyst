import type { ReactNode } from 'react'
import { ApiError } from '../api/errors'
import type { QueryLike } from './IndexPage'
import { PageHeader, type PageHeaderProps } from './PageHeader'
import { PageSkeleton } from './PageSkeleton'
import { SectionCard } from './SectionCard'
import { withSideNav } from './SideNavPage'
import { useScrollToHash } from './scrollToHash'

export interface DetailSection {
  id: string
  title: string
  badges?: ReactNode
  meta?: ReactNode
  actions?: ReactNode
  body: ReactNode
  footer?: ReactNode
  collapsible?: 'open' | 'closed'
  frame?: boolean
  tone?: 'danger'
}

export type DetailHeader = Omit<PageHeaderProps, 'eyebrow'> & { eyebrow: string }

export interface DetailPageProps<T> {
  query: QueryLike<T>
  header: (entity: T) => DetailHeader
  notes?: (entity: T) => ReactNode // zero or more <Note>
  sections: (entity: T) => DetailSection[] // main column
  aside?: (entity: T) => DetailSection[] // facts column
  loading: ReactNode
  failed?: ReactNode
  notFound: ReactNode // shown when query.error is ApiError with status 404
  wide?: boolean
  variant?: 'default' | 'showcase'
  /** A secondary sidebar of sibling pages (`SideNav`): the page renders
      inside `SideNavPage` beside it. */
  nav?: ReactNode
  children?: ReactNode
}

function isNotFound(error: unknown): boolean {
  return error instanceof ApiError && error.status === 404
}

function Section({ section }: { section: DetailSection }) {
  if (section.frame === false) {
    return (
      <section
        id={section.id}
        className="detail-page__open"
        aria-labelledby={`${section.id}-title`}
      >
        <div className="detail-page__open-head">
          <h3 id={`${section.id}-title`} className="detail-page__open-title">
            {section.title}
          </h3>
          {section.badges}
          {section.actions && <div className="detail-page__open-actions">{section.actions}</div>}
        </div>
        {section.meta && <div className="pattern-section__meta">{section.meta}</div>}
        <div className="detail-page__open-body">{section.body}</div>
        {section.footer && <p className="detail-page__section-footer">{section.footer}</p>}
      </section>
    )
  }
  return (
    <SectionCard
      id={section.id}
      title={section.title}
      badges={section.badges}
      meta={section.meta}
      actions={section.actions}
      collapsible={section.collapsible}
      tone={section.tone}
    >
      {section.body}
      {section.footer && <p className="detail-page__section-footer">{section.footer}</p>}
    </SectionCard>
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
  wide = false,
  variant = 'default',
  nav,
  children,
}: DetailPageProps<T>) {
  useScrollToHash(query.data !== undefined)
  if (query.isPending) return withSideNav(nav, <PageSkeleton kind="detail" label={loading} />)
  if (query.isError) {
    if (isNotFound(query.error)) return withSideNav(nav, <>{notFound}</>)
    return failed !== undefined ? withSideNav(nav, <>{failed}</>) : null
  }
  const entity = query.data as T
  const mainSections = sections(entity)
  const asideSections = aside?.(entity) ?? []
  const single = mainSections.length === 0
  return withSideNav(
    nav,
    <>
      <div className="detail-page" data-variant={variant}>
        <PageHeader {...header(entity)} />
        {notes?.(entity)}
        <div
          className={`detail-page__cols${single || wide ? ' detail-page__cols--single' : ''}`}
          data-aside={asideSections.some((s) => s.frame) ? 'framed' : undefined}
        >
          <div className="detail-page__main">
            {(single ? asideSections : mainSections).map((s) => (
              <Section key={s.id} section={s} />
            ))}
          </div>
          {!single && asideSections.length > 0 && (
            <div className="detail-page__aside">
              {asideSections.map((s) => (
                <Section key={s.id} section={{ ...s, frame: s.frame ?? false }} />
              ))}
            </div>
          )}
        </div>
      </div>
      {children}
    </>,
  )
}
