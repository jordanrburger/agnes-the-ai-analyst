import { IconButton } from './IconButton'
import { ChevronsDownUp, ChevronsUpDown } from '@keboola/design/icons'
import { useEffect, useState, type ReactNode } from 'react'
import { ApiError } from '../api/errors'
import type { QueryLike } from './IndexPage'
import { PageHeader, type PageHeaderProps } from './PageHeader'
import { usePaneTitleTag } from './PaneHost'
import { PageSkeleton } from './PageSkeleton'
import { SectionCard } from './SectionCard'
import { StateView } from './StateView'
import { stateAction } from './IndexBody'
import { withSideNav } from './SideNavPage'
import { useScrollToHash } from './scrollToHash'

export interface DetailSection {
  id: string
  title: string
  badges?: ReactNode
  meta?: ReactNode
  description?: ReactNode
  actions?: ReactNode
  body: ReactNode
  footer?: ReactNode
  collapsible?: 'open' | 'closed'
  open?: boolean
  onOpenChange?: (open: boolean) => void
  icon?: ReactNode
  frame?: boolean
  tone?: 'danger'
  hidden?: boolean
}

export type DetailHeader = PageHeaderProps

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
  stickyAside?: boolean
  sectionsBar?: boolean
  rememberSections?: boolean
  sectionMemoryKey?: (sectionId: string) => string
  variant?: 'default' | 'showcase'
  nav?: ReactNode
  children?: ReactNode
}

const SECTIONS_BAR_HEIGHT = 24
const SECTIONS_COLUMN_GAP = 14

const SECTIONS_BAR_STYLE = {
  display: 'flex',
  justifyContent: 'flex-end',
  alignItems: 'center',
  gap: 2,
  height: SECTIONS_BAR_HEIGHT,
} as const

const SECTIONS_BUTTON_STYLE = {
  width: SECTIONS_BAR_HEIGHT,
  height: SECTIONS_BAR_HEIGHT,
  minWidth: SECTIONS_BAR_HEIGHT,
  padding: 0,
  color: 'var(--ds-text-muted)',
} as const

function readAnchor(): string {
  if (typeof window === 'undefined') return ''
  try {
    return decodeURIComponent(window.location.hash.slice(1))
  } catch {
    return ''
  }
}

const PREFIX = 'agnes.section.'

function storage(): Storage | null {
  try {
    return window.localStorage
  } catch {
    return null
  }
}

function rememberedOpen(id: string): boolean | undefined {
  try {
    const value = storage()?.getItem(PREFIX + id)
    return value === 'open' ? true : value === 'closed' ? false : undefined
  } catch {
    return undefined
  }
}

function rememberOpen(id: string, open: boolean): void {
  try {
    storage()?.setItem(PREFIX + id, open ? 'open' : 'closed')
  } catch {
    return
  }
}

function isNotFound(error: unknown): boolean {
  return error instanceof ApiError && error.status === 404
}

function Section({
  section,
  titleAs,
  open,
  onOpenChange,
}: {
  section: DetailSection
  titleAs: 'h2' | 'h3'
  open?: boolean
  onOpenChange?: (open: boolean) => void
}) {
  if (section.frame === false) {
    const titled = section.title.trim() !== ''
    const TitleTag = titleAs
    return (
      <section
        id={section.id}
        className="detail-page__open"
        aria-labelledby={titled ? `${section.id}-title` : undefined}
      >
        {(titled || section.badges || section.actions) && (
          <div className="detail-page__open-head">
            {titled && (
              <TitleTag id={`${section.id}-title`} className="detail-page__open-title">
                {section.title}
              </TitleTag>
            )}
            {section.badges}
            {section.actions && <div className="detail-page__open-actions">{section.actions}</div>}
          </div>
        )}
        {section.meta && <div className="pattern-section__meta">{section.meta}</div>}
        {section.description && (
          <p className="pattern-section__description">{section.description}</p>
        )}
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
      description={section.description}
      actions={section.actions}
      collapsible={section.collapsible}
      icon={section.icon}
      open={open}
      onOpenChange={onOpenChange}
      tone={section.tone}
      titleAs={titleAs}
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
  stickyAside = false,
  sectionsBar = false,
  rememberSections = false,
  sectionMemoryKey = (sectionId: string) => sectionId,
  variant = 'default',
  nav,
  children,
}: DetailPageProps<T>) {
  const sectionTitleAs = usePaneTitleTag() === 'h1' ? 'h2' : 'h3'
  const [openIds, setOpenIds] = useState<Record<string, boolean>>({})
  const [anchor, setAnchor] = useState(readAnchor)
  useEffect(() => {
    const onHash = () => {
      const id = readAnchor()
      setAnchor(id)
      if (id) setOpenIds((prev) => ({ ...prev, [id]: true }))
    }
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])
  useScrollToHash(query.data !== undefined)
  if (query.isPending) return withSideNav(nav, <PageSkeleton kind="detail" label={loading} />)
  if (query.isError) {
    if (isNotFound(query.error)) return withSideNav(nav, <>{notFound}</>)
    return withSideNav(
      nav,
      failed !== undefined ? (
        <>{failed}</>
      ) : (
        <StateView
          state="failed"
          message="This page could not be loaded."
          action={stateAction(
            'failed',
            undefined,
            undefined,
            query.refetch ? () => void query.refetch?.() : undefined,
          )}
        />
      ),
    )
  }
  const entity = query.data as T
  const mainSections = sections(entity)
  const asideSections = aside?.(entity) ?? []
  const single = mainSections.length === 0
  const foldable = mainSections.filter((s) => !s.hidden && s.collapsible && s.frame !== false)
  const remembered = (id: string) =>
    rememberSections ? rememberedOpen(sectionMemoryKey(id)) : undefined
  const isOpen = (s: DetailSection) =>
    s.open ?? openIds[s.id] ?? (s.id === anchor || (remembered(s.id) ?? s.collapsible === 'open'))
  const choose = (choices: [string, boolean][]) => {
    if (rememberSections) for (const [id, open] of choices) rememberOpen(sectionMemoryKey(id), open)
    setOpenIds((prev) => ({ ...prev, ...Object.fromEntries(choices) }))
  }
  const setAll = (open: boolean) => {
    foldable.forEach((section) => section.onOpenChange?.(open))
    choose(foldable.map((s) => [s.id, open]))
  }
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
            {!single && sectionsBar && foldable.length > 1 && (
              <div role="group" aria-label="All sections" style={SECTIONS_BAR_STYLE}>
                <IconButton
                  variant="invisible"
                  size="icon"
                  label="Expand all"
                  style={SECTIONS_BUTTON_STYLE}
                  onClick={() => setAll(true)}
                >
                  <ChevronsUpDown aria-hidden size={15} />
                </IconButton>
                <IconButton
                  variant="invisible"
                  size="icon"
                  label="Collapse all"
                  style={SECTIONS_BUTTON_STYLE}
                  onClick={() => setAll(false)}
                >
                  <ChevronsDownUp aria-hidden size={15} />
                </IconButton>
              </div>
            )}
            {(single ? asideSections : mainSections).map((s) => (
              <div key={s.id} hidden={s.hidden}>
                <Section
                  section={s}
                  titleAs={sectionTitleAs}
                  open={s.collapsible && s.frame !== false ? isOpen(s) : undefined}
                  onOpenChange={(next) => {
                    s.onOpenChange?.(next)
                    choose([[s.id, next]])
                  }}
                />
              </div>
            ))}
          </div>
          {!single && asideSections.length > 0 && (
            <div
              className="detail-page__aside"
              data-sticky={stickyAside ? '' : undefined}
              style={
                sectionsBar && foldable.length > 1
                  ? { marginTop: SECTIONS_BAR_HEIGHT + SECTIONS_COLUMN_GAP }
                  : undefined
              }
            >
              {asideSections.map((s) => (
                <Section
                  key={s.id}
                  section={{ ...s, frame: s.frame ?? false }}
                  titleAs={sectionTitleAs}
                />
              ))}
            </div>
          )}
        </div>
      </div>
      {children}
    </>,
  )
}
