import { Card, CopyField, TooltipProvider } from '@keboola/design'
import { Markdown, remarkHeadingImages } from './markdown'
import { DIAGRAM_LANGUAGES } from './diagramLanguages'
import {
  Children,
  isValidElement,
  useMemo,
  useRef,
  type ComponentProps,
  type ReactNode,
} from 'react'
import { ApiError } from '../api/errors'
import { Note } from './Note'
import { PageHeader, type PageHeaderProps } from './PageHeader'
import { PageSkeleton } from './PageSkeleton'
import { useScrollToHash } from './scrollToHash'
import { runReadingOn } from './runReading'
import { useTableEdgeCue } from './tableEdgeCue'
import type { QueryLike } from './IndexPage'
import {
  CapabilityGrid,
  DiagramFigure,
  DividerBand,
  ScreenshotFigure,
  type ProseDocBlock,
} from './ProseBlocks'
import {
  focusableTablesRemarkPlugin,
  outlineOf,
  proseRemarkPlugin,
  sectionsRemarkPlugin,
  uniqueIds,
  type ProseHeading,
} from './prose'
import './patterns.css'
import './ProseView.css'

export { useScrollToHash }
export { ProseInline, type ProseInlineProps } from './ProseInline'
export type { ProseDocBlock } from './ProseBlocks'

type MarkdownComponents = NonNullable<ComponentProps<typeof Markdown>['components']>

export interface ProseNavItem {
  href: string
  label: string
  current?: boolean
}

export interface ProseNavGroup {
  heading?: string
  items: ProseNavItem[]
}

export interface ProseNav {
  label: string
  groups: ProseNavGroup[]
}

export type ProseLayout = 'article' | 'cards'

export type ServerSanitizedHtml = string & { readonly __serverSanitized: true }

type ProseBody<T> =
  | {
      source?: (entity: T) => string
      html?: never
      blocks?: never
      toc?: boolean
      layout?: ProseLayout
    }
  | {
      blocks: (entity: T) => ProseDocBlock[]
      source?: never
      html?: never
      toc?: boolean
      layout?: ProseLayout
    }
  | {
      html: (entity: T) => ServerSanitizedHtml
      source?: never
      blocks?: never
      toc?: never
      layout?: never
    }

export type ProseViewProps<T> = ProseBody<T> & {
  query: QueryLike<T>
  header: (entity: T) => PageHeaderProps
  nav?: (entity: T) => ProseNav
  notes?: (entity: T) => ReactNode
  footer?: (entity: T) => ReactNode
  loading: ReactNode
  failed?: ReactNode
  notFound: ReactNode
  title?: string
}

function isNotFound(error: unknown): boolean {
  return error instanceof ApiError && error.status === 404
}

type HeadingTag = 'h2' | 'h3' | 'h4'

function heading(Tag: HeadingTag) {
  return function ProseHeadingElement({ id, children }: { id?: string; children?: ReactNode }) {
    return (
      <Tag
        id={id}
        className="prose-view__heading"
        aria-labelledby={id ? `${id}__title` : undefined}
      >
        {id ? <span id={`${id}__title`}>{children}</span> : children}
        {id ? (
          <a
            className="prose-view__anchor"
            href={`#${id}`}
            aria-label={`Link to ${textOf(children)}`}
          >
            #
          </a>
        ) : null}
      </Tag>
    )
  }
}

function Callout({ children, ...props }: { children?: ReactNode; 'data-callout'?: string }) {
  return <Note tone={props['data-callout'] === 'warn' ? 'warn' : 'neutral'}>{children}</Note>
}

function Steps({ children, start }: { children?: ReactNode; start?: number }) {
  const style =
    start !== undefined && start !== 1 ? { counterReset: `prose-step ${start - 1}` } : undefined
  return (
    <ol className="prose-view__steps" style={style}>
      {children}
    </ol>
  )
}

const COMPONENTS: MarkdownComponents = {
  h1: heading('h2'),
  h2: heading('h2'),
  h3: heading('h3'),
  h4: heading('h4'),
  h5: heading('h4'),
  h6: heading('h4'),
  blockquote: Callout,
  ol: Steps,
}

function Section({ children }: { children?: ReactNode }) {
  return (
    <Card padding="none" className="prose-view__section">
      <Card.Content padded>{children}</Card.Content>
    </Card>
  )
}

interface CodeProps {
  className?: string
  alt?: string
  children?: ReactNode
}

function textOf(node: ReactNode): string {
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  if (Array.isArray(node)) return node.map(textOf).join('')
  if (isValidElement<CodeProps>(node)) {
    return node.props.children === undefined ? (node.props.alt ?? '') : textOf(node.props.children)
  }
  return ''
}

function codeBlock(children: ReactNode): { code: string; language: string } {
  const [first] = Children.toArray(children)
  const className = isValidElement<CodeProps>(first) ? (first.props.className ?? '') : ''
  return {
    code: textOf(children).replace(/\n$/, ''),
    language: /language-([\w-]+)/.exec(className)?.[1] ?? '',
  }
}

const COPY_MAX_LINES = 40

function CopyBlock({ children }: { children?: ReactNode }) {
  const { code, language } = codeBlock(children)
  if (DIAGRAM_LANGUAGES.includes(language)) {
    return <Markdown>{`\`\`\`${language}\n${code}\n\`\`\``}</Markdown>
  }
  return (
    <CopyField.Root value={code} mono maxLines={COPY_MAX_LINES} className="prose-view__copy">
      <CopyField.Box>
        <CopyField.Children>{code}</CopyField.Children>
        <CopyField.Button />
      </CopyField.Box>
    </CopyField.Root>
  )
}

const CARD_COMPONENTS: MarkdownComponents = {
  ...COMPONENTS,
  section: Section,
  pre: CopyBlock,
}

function Toc({ outline }: { outline: ProseHeading[] }) {
  return (
    <nav className="prose-view__toc" aria-label="On this page">
      <h2 className="prose-view__toc-title">On this page</h2>
      <ul>
        {outline.map((entry) => (
          <li key={entry.id} className={entry.level > 2 ? 'prose-view__toc-sub' : undefined}>
            <a href={`#${entry.id}`}>{entry.text}</a>
          </li>
        ))}
      </ul>
    </nav>
  )
}

function SiblingNav({ nav }: { nav: ProseNav }) {
  return (
    <nav className="prose-view__nav" aria-label={nav.label}>
      {nav.groups.map((group, index) => (
        <div key={group.heading ?? index} className="prose-view__nav-group">
          {group.heading && <h2 className="prose-view__nav-heading">{group.heading}</h2>}
          <ul>
            {group.items.map((item) => (
              <li key={item.href}>
                <a href={item.href} aria-current={item.current ? 'page' : undefined}>
                  {item.label}
                </a>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </nav>
  )
}

function ScrollToHash({ source }: { source: string }) {
  useScrollToHash(source)
  return null
}

const MIN_TOC_ENTRIES = 2

function tocEntriesOf(outline: ProseHeading[]): ProseHeading[] {
  return outline.filter((entry) => (entry.level === 2 || entry.level === 3) && entry.text !== '')
}

interface ProseMarkdownProps {
  source: string
  outline: ProseHeading[]
  layout: ProseLayout
}

function ProseMarkdown({ source, outline, layout }: ProseMarkdownProps) {
  const plugins = useMemo(
    () =>
      layout === 'cards'
        ? [
            proseRemarkPlugin(outline),
            focusableTablesRemarkPlugin,
            sectionsRemarkPlugin(),
            remarkHeadingImages,
          ]
        : [proseRemarkPlugin(outline), focusableTablesRemarkPlugin, remarkHeadingImages],
    [outline, layout],
  )
  const body = useRef<HTMLDivElement>(null)
  useTableEdgeCue(body, source, runReadingOn())
  return (
    <div ref={body} className={`prose-view__body prose-view__body--${layout}`}>
      <Markdown
        remarkPlugins={plugins}
        components={layout === 'cards' ? CARD_COMPONENTS : COMPONENTS}
      >
        {source}
      </Markdown>
    </div>
  )
}

export interface ProseBlockProps {
  source: string
  toc?: boolean
  layout?: ProseLayout
}

export function ProseBlock({ source, toc = false, layout = 'article' }: ProseBlockProps) {
  const outline = useMemo(() => outlineOf(source), [source])
  const tocEntries = tocEntriesOf(outline)
  return (
    <TooltipProvider>
      {toc && tocEntries.length >= MIN_TOC_ENTRIES && <Toc outline={tocEntries} />}
      <ProseMarkdown source={source} outline={outline} layout={layout} />
      <ScrollToHash source={source} />
    </TooltipProvider>
  )
}

export interface PlacedBlock {
  block: ProseDocBlock
  outline: ProseHeading[]
  headingId?: string
}

export function placeBlocks(blocks: ProseDocBlock[]): {
  placed: PlacedBlock[]
  outline: ProseHeading[]
} {
  const reserved = blocks.flatMap((block) =>
    (block.kind === 'prose' || block.kind === 'capabilities') && block.id ? [block.id] : [],
  )
  const next = uniqueIds(reserved)
  const outline: ProseHeading[] = []
  const placed = blocks.map((block): PlacedBlock => {
    if (block.kind === 'prose') {
      const own = outlineOf(block.source, next, block.id)
      outline.push(...own)
      return { block, outline: own }
    }
    if (block.kind === 'capabilities' && block.title) {
      const headingId = next(block.title, block.id)
      outline.push({ level: 2, line: 0, id: headingId, text: block.title })
      return { block, outline: [], headingId }
    }
    return { block, outline: [] }
  })
  return { placed, outline }
}

const CapabilitiesHeading = heading('h2')

function DocBlock({ entry, layout }: { entry: PlacedBlock; layout: ProseLayout }) {
  const { block } = entry
  switch (block.kind) {
    case 'prose':
      return <ProseMarkdown source={block.source} outline={entry.outline} layout={layout} />
    case 'capabilities':
      return (
        <section className="prose-view__capabilities-section">
          {block.title && (
            <CapabilitiesHeading id={entry.headingId}>{block.title}</CapabilitiesHeading>
          )}
          <CapabilityGrid items={block.items} />
        </section>
      )
    case 'screenshot':
      return <ScreenshotFigure {...block} />
    case 'diagram':
      return <DiagramFigure {...block} />
    case 'divider':
      return <DividerBand label={block.label} />
  }
}

export function docBlockNode(entry: PlacedBlock, layout: ProseLayout = 'article'): ReactNode {
  return <DocBlock entry={entry} layout={layout} />
}

export interface ProseDocumentProps {
  blocks: ProseDocBlock[]
  toc?: boolean
  layout?: ProseLayout
}

export function ProseDocument({ blocks, toc = false, layout = 'article' }: ProseDocumentProps) {
  const { placed, outline } = useMemo(() => placeBlocks(blocks), [blocks])
  const tocEntries = tocEntriesOf(outline)
  const anchor = outline.map((entry) => entry.id).join('|')
  return (
    <TooltipProvider>
      {toc && tocEntries.length >= MIN_TOC_ENTRIES && <Toc outline={tocEntries} />}
      <div className="prose-view__doc">
        {placed.map((entry, index) => (
          <DocBlock key={index} entry={entry} layout={layout} />
        ))}
      </div>
      <ScrollToHash source={anchor} />
    </TooltipProvider>
  )
}

export interface ProseHtmlProps {
  html: ServerSanitizedHtml
  inline?: boolean
}

export function ProseHtml({ html, inline = false }: ProseHtmlProps) {
  if (inline) {
    return <span className="prose-view__inline" dangerouslySetInnerHTML={{ __html: html }} />
  }
  return (
    <>
      <div
        className="prose-view__body prose-view__body--article news-content"
        dangerouslySetInnerHTML={{ __html: html }}
      />
      <ScrollToHash source={html} />
    </>
  )
}

export function ProseView<T>({
  query,
  header,
  source,
  html,
  blocks,
  toc = false,
  layout = 'article',
  nav,
  notes,
  footer,
  loading,
  failed,
  notFound,
  title,
}: ProseViewProps<T>) {
  if (query.isPending) return <PageSkeleton kind="prose" nav={nav !== undefined} label={loading} />
  if (query.isError) {
    const state = isNotFound(query.error) ? notFound : failed
    if (state === undefined) return null
    if (!title) return <>{state}</>
    return (
      <div className="prose-view">
        <article className="prose-view__article">
          <PageHeader title={title} />
          {state}
        </article>
      </div>
    )
  }
  const entity = query.data as T
  const sibling = nav?.(entity)
  return (
    <div className={`prose-view${sibling ? ' prose-view--with-nav' : ''}`}>
      {sibling && <SiblingNav nav={sibling} />}
      <article className="prose-view__article">
        <PageHeader {...header(entity)} />
        {notes && <div className="prose-view__notes">{notes(entity)}</div>}
        {html ? (
          <ProseHtml html={html(entity)} />
        ) : blocks ? (
          <ProseDocument blocks={blocks(entity)} toc={toc} layout={layout} />
        ) : (
          <ProseBlock source={source?.(entity) ?? ''} toc={toc} layout={layout} />
        )}
        {footer && <footer className="prose-view__footer">{footer(entity)}</footer>}
      </article>
    </div>
  )
}
