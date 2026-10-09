import type { ReactNode } from 'react'
import { ApiError } from '../api/errors'
import type { QueryLike } from './IndexPage'
import { PageHeader, type PageHeaderProps } from './PageHeader'
import { SectionCard } from './SectionCard'

export interface DetailSection {
  id: string
  title: string
  badges?: ReactNode
  meta?: ReactNode
  actions?: ReactNode
  body: ReactNode
  footer?: ReactNode
  collapsible?: 'open' | 'closed'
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

function Section({ section }: { section: DetailSection }) {
  return (
    <SectionCard
      id={section.id}
      title={section.title}
      badges={section.badges}
      meta={section.meta}
      actions={section.actions}
      collapsible={section.collapsible}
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
  children,
}: DetailPageProps<T>) {
  if (query.isPending) return <>{loading}</>
  if (query.isError) {
    if (isNotFound(query.error)) return <>{notFound}</>
    return failed !== undefined ? <>{failed}</> : null
  }
  const entity = query.data as T
  const mainSections = sections(entity)
  const asideSections = aside?.(entity) ?? []
  const single = mainSections.length === 0
  return (
    <>
      <div className="detail-page">
        <PageHeader {...header(entity)} />
        {notes?.(entity)}
        <div className={`detail-page__cols${single ? ' detail-page__cols--single' : ''}`}>
          <div className="detail-page__main">
            {(single ? asideSections : mainSections).map((s) => (
              <Section key={s.id} section={s} />
            ))}
          </div>
          {!single && asideSections.length > 0 && (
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
