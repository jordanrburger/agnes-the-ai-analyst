import { AppLink } from '../../patterns/AppLink'
import { Badge, Button, FormGroup, Label, Tooltip } from '@keboola/design'
import { ExternalLink, X } from '@keboola/design/icons'
import { useEffect, useState, type MouseEvent } from 'react'
import { IndexBody, matchesAllTerms, SidePanel, StateView, StatusMark } from '../../patterns'
import { AgentPrompt } from './AgentPrompt'
import { T } from './styles'
import { dateText } from './columns'
import { readableName } from '../library/ask'
import { useLookNext } from '../../patterns/look'

const ownerOf = (row: Pick<DesignSystemRow, 'owner_name' | 'owner_email'>, readable: boolean) =>
  readable
    ? row.owner_name || (row.owner_email ? readableName(row.owner_email) : '')
    : (row.owner_email ?? '')

export interface DesignSystemRow {
  id: string
  slug?: string | null
  name?: string | null
  description?: string | null
  owner_email?: string | null
  owner_name?: string | null
  guide_url?: string | null
  head_version?: number | null
  forked_from?: Record<string, unknown> | null
  updated_at?: string | null
  swatches?: Record<string, string | string[]> | null
  font_links?: string[] | null
}

type Swatches = Record<string, string | string[]>

function swatch(swatches: Swatches, role: string): string | undefined {
  const value = swatches[role]
  return typeof value === 'string' ? value : undefined
}

function palette(swatches: Swatches): string[] {
  const chart = Array.isArray(swatches.chart_palette) ? swatches.chart_palette : []
  const accent = swatch(swatches, 'accent')
  return [...new Set([accent, ...chart].filter((c): c is string => Boolean(c)))].slice(0, 5)
}

const FONTS_STYLESHEET = '/static/artifacts/fonts/fonts.css'

export function useDesignSystemFonts(links: readonly string[] = []) {
  const hrefs = JSON.stringify([FONTS_STYLESHEET, ...links])
  useEffect(() => {
    const loaded = new Set(
      Array.from(document.head.querySelectorAll('link[rel="stylesheet"]'), (l) =>
        l.getAttribute('href'),
      ),
    )
    for (const href of JSON.parse(hrefs) as string[]) {
      if (loaded.has(href) || !/^\/static\/[^\s]*$/.test(href)) continue
      const link = document.createElement('link')
      link.rel = 'stylesheet'
      link.href = href
      document.head.appendChild(link)
      loaded.add(href)
    }
  }, [hrefs])
}

export function fontName(stack: string | undefined): string | undefined {
  const first = stack?.trim().match(/^(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)'|([^,]*))/)
  const name = (first?.[1] ?? first?.[2] ?? first?.[3])?.replace(/\\(.)/g, '$1').trim()
  return name || undefined
}

function Specimen({ swatches, large = false }: { swatches: Swatches; large?: boolean }) {
  const text = swatch(swatches, 'text')
  const accent = swatch(swatches, 'accent')
  return (
    <div
      aria-hidden
      className={
        large
          ? 'tw:flex tw:flex-col tw:gap-4 tw:rounded-lg'
          : 'tw:flex tw:items-center tw:justify-between tw:gap-3 tw:rounded-lg'
      }
      style={{
        background: swatch(swatches, 'background'),
        boxShadow: `inset 0 0 0 1px ${swatch(swatches, 'border') ?? T.borderLight}`,
        padding: large ? '20px 20px' : '10px 14px',
      }}
    >
      <span className="tw:flex tw:min-w-0 tw:flex-col tw:gap-1">
        <span
          style={{
            fontFamily: swatch(swatches, 'font_heading'),
            fontSize: large ? 28 : 22,
            lineHeight: 1.1,
            color: text,
          }}
        >
          Aa
        </span>
        {large && (
          <span
            className="tw:truncate"
            title="The quick brown fox jumps over the lazy dog"
            style={{
              fontFamily: swatch(swatches, 'font_body'),
              fontSize: 14,
              color: swatch(swatches, 'muted') ?? text,
            }}
          >
            The quick brown fox jumps over the lazy dog
          </span>
        )}
      </span>
      <span className="tw:flex tw:shrink-0 tw:items-center tw:gap-1.5">
        {palette(swatches).map((colour) => (
          <span
            key={colour}
            style={{
              width: large ? 20 : 14,
              height: large ? 20 : 14,
              borderRadius: '50%',
              background: colour,
            }}
          />
        ))}
        {large && accent && (
          <span
            className="tw:ml-2 tw:text-xs tw:font-semibold"
            style={{
              background: accent,
              color: swatch(swatches, 'on_accent'),
              borderRadius: swatch(swatches, 'radius'),
              fontFamily: swatch(swatches, 'font_body'),
              padding: '4px 10px',
            }}
          >
            Button
          </span>
        )}
      </span>
    </div>
  )
}

export function matchesDesignSystem(row: DesignSystemRow, q: string | undefined): boolean {
  if (!q) return true
  return matchesAllTerms([row.name ?? '', row.slug ?? '', row.description ?? ''], q)
}

function VersionCell({ row }: { row: DesignSystemRow }) {
  return (
    <span className="tw:flex tw:items-center tw:gap-1.5">
      {row.head_version ? (
        <Badge color="gray-inverse">v{row.head_version}</Badge>
      ) : (
        <StatusMark tone="draft" label="No version yet" />
      )}
      {row.forked_from && <Badge color="gray-inverse">Forked</Badge>}
    </span>
  )
}

function GuideLink({ row }: { row: DesignSystemRow }) {
  if (!row.guide_url || !row.head_version) return null
  return (
    <AppLink
      href={row.guide_url}
      target="_blank"
      rel="noopener noreferrer"
      className="tw:inline-flex tw:items-center tw:gap-1 tw:whitespace-nowrap tw:text-sm"
      style={{ color: T.link }}
      data-row-activate-ignore
    >
      Open style guide
      <ExternalLink aria-hidden size={14} />
    </AppLink>
  )
}

export function designSystemKey(row: DesignSystemRow): string {
  return row.slug || row.id
}

export function designSystemSel(row: DesignSystemRow): string {
  return `design:${designSystemKey(row)}`
}

function firstVersionPrompt(row: DesignSystemRow): string {
  return `Build the first version of the Agnes design system ${row.slug} from our brand guidelines and our codebase. Follow the artifact-publisher skill and push the bundle with agnes design-system version ${row.slug} bundle.json.`
}

export function designSystemChatPrompt(row: DesignSystemRow): string {
  return `Use the ${row.name || row.slug} design system (Agnes design system ${row.slug}) for how the artifact looks.`
}

function designSystemHref(row: DesignSystemRow): string {
  return `/artifacts?view=systems&sel=${encodeURIComponent(designSystemSel(row))}`
}

function plainClick(event: MouseEvent<HTMLElement>): boolean {
  return !(event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0)
}

export function DesignSystemCard({
  row,
  selected,
  onSelect,
}: {
  row: DesignSystemRow
  selected: boolean
  onSelect: () => void
}) {
  const lookNext = useLookNext()
  const { label, title } = dateText(row.updated_at, undefined, lookNext)
  return (
    <div className="tw:flex tw:h-full tw:flex-col tw:gap-2">
      {row.swatches ? (
        <Specimen swatches={row.swatches} />
      ) : (
        <div
          className="tw:flex tw:items-center tw:rounded-lg tw:text-xs"
          style={{
            background: T.surfaceDim,
            color: T.textMuted,
            padding: '10px 14px',
            minHeight: 46,
          }}
        >
          No preview until its first version
        </div>
      )}
      <div className="tw:flex tw:items-start tw:justify-between tw:gap-3">
        <h3 className="tw:min-w-0 tw:text-base tw:font-semibold" style={{ margin: 0 }}>
          <AppLink
            href={designSystemHref(row)}
            aria-current={selected ? 'true' : undefined}
            data-row-title={designSystemSel(row)}
            data-card-title=""
            onClick={(event) => {
              if (!plainClick(event)) return
              event.preventDefault()
              onSelect()
            }}
            className="tw:rounded tw:text-foreground tw:focus-visible:outline-none tw:focus-visible:ring-2 tw:focus-visible:ring-ring/50"
            style={{ textDecoration: 'none' }}
          >
            {row.name || row.slug}
          </AppLink>
        </h3>
        <VersionCell row={row} />
      </div>
      {row.description && (
        <p
          className="tw:line-clamp-2 tw:text-sm"
          title={row.description}
          style={{ color: T.textSecondary, margin: 0 }}
        >
          {row.description}
        </p>
      )}
      <span className="tw:mt-auto tw:truncate tw:text-xs" style={{ color: T.textMuted }}>
        <span title={title}>Updated {label}</span>
        {ownerOf(row, lookNext) && ` · ${ownerOf(row, lookNext)}`}
      </span>
    </div>
  )
}

export function DesignSystemsList({
  rows,
  state,
  searching,
  canAddStarters,
  selectedKey,
  onSelect,
  onNew,
  onClearSearch,
}: {
  rows: DesignSystemRow[]
  state: 'loading' | 'failed' | 'ready'
  searching: boolean
  canAddStarters: boolean
  selectedKey: string | undefined
  onSelect: (row: DesignSystemRow) => void
  onNew: () => void
  onClearSearch: () => void
}) {
  useDesignSystemFonts(rows.flatMap((row) => row.font_links ?? []))
  if (state === 'ready' && rows.length === 0)
    return searching ? (
      <StateView
        state="nothing_found"
        message="No design system matches this search."
        action={
          <Button type="button" variant="secondary" size="small" onClick={onClearSearch}>
            Clear search
          </Button>
        }
      />
    ) : (
      <StateView
        state="empty"
        message={
          canAddStarters
            ? 'No design systems yet. Add the starter design systems, or create one and publish its first version with agnes design-system version.'
            : 'No design systems yet. Create one, then publish its first version with agnes design-system version.'
        }
        action={
          <Button type="button" variant="primary" size="small" onClick={onNew}>
            New design system
          </Button>
        }
      />
    )
  if (state === 'loading') return <StateView state="loading" message="Loading design systems…" />
  if (state === 'failed')
    return <StateView state="failed" message="The design systems could not be loaded." />
  return (
    <IndexBody<DesignSystemRow>
      view="cards"
      columns={[]}
      rows={rows}
      rowKey={designSystemKey}
      state="ready"
      messages={{ loading: 'Loading design systems…', empty: null }}
      selectedKey={selectedKey ?? null}
      onRowActivate={onSelect}
      card={(row) => (
        <DesignSystemCard
          row={row}
          selected={selectedKey === designSystemKey(row)}
          onSelect={() => onSelect(row)}
        />
      )}
    />
  )
}

export function DesignSystemDetails({
  row,
  inSheet,
  onClose,
  onUse,
}: {
  row: DesignSystemRow
  inSheet: boolean
  onClose: () => void
  onUse: (row: DesignSystemRow) => void
}) {
  useDesignSystemFonts(row.font_links ?? [])
  const lookNext = useLookNext()
  const { label, title } = dateText(row.updated_at, undefined, lookNext)
  const published = Boolean(row.head_version)
  return (
    <div className="tw:flex tw:flex-col tw:gap-6">
      <div className="tw:flex tw:flex-col tw:gap-3">
        <div className="tw:flex tw:items-center tw:justify-between tw:gap-1">
          <span className="tw:text-xs tw:font-medium" style={{ color: T.textMuted }}>
            {inSheet ? null : 'Design system'}
          </span>
          <span className="tw:flex tw:items-center tw:gap-1">
            {published && row.guide_url && (
              <Tooltip tooltip="Open style guide" triggerAsChild>
                <Button asChild variant="invisible" size="small">
                  <AppLink
                    href={row.guide_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    aria-label="Open style guide"
                  >
                    <ExternalLink aria-hidden size={16} />
                  </AppLink>
                </Button>
              </Tooltip>
            )}
            {!inSheet && (
              <Button
                type="button"
                variant="invisible"
                size="small"
                aria-label="Close details"
                onClick={onClose}
              >
                <X aria-hidden size={16} />
              </Button>
            )}
          </span>
        </div>
        <h2 className="tw:text-xl tw:font-semibold" style={{ color: T.text, margin: 0 }}>
          {row.name || row.slug}
        </h2>
        <VersionCell row={row} />
        {row.description && (
          <p className="tw:text-sm" style={{ color: T.textSecondary, margin: 0, lineHeight: 1.5 }}>
            {row.description}
          </p>
        )}
        {row.swatches && <Specimen swatches={row.swatches} large />}
      </div>
      {published ? (
        <section className="tw:flex tw:flex-col tw:gap-3" aria-label="Use it">
          <AgentPrompt prompt={designSystemChatPrompt(row)} />
          <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-3">
            <Button type="button" variant="secondary" size="small" onClick={() => onUse(row)}>
              Use in new artifact
            </Button>
            <span className="tw:text-xs" style={{ color: T.textMuted }}>
              The artifact renders with this look.
            </span>
          </span>
        </section>
      ) : (
        <section className="tw:flex tw:flex-col tw:gap-3" aria-label="Publish a first version">
          <p className="tw:text-sm" style={{ color: T.textSecondary, margin: 0 }}>
            No version yet, so artifacts can&apos;t use it. Ask your agent to build its first
            version.
          </p>
          <AgentPrompt prompt={firstVersionPrompt(row)} />
        </section>
      )}
      <dl
        className="tw:grid tw:gap-x-4 tw:gap-y-2 tw:text-sm"
        style={{ gridTemplateColumns: 'max-content minmax(0, 1fr)', margin: 0 }}
      >
        <dt style={{ color: T.textMuted }}>Short name</dt>
        <dd className="tw:font-mono" style={{ color: T.text, margin: 0 }}>
          {row.slug}
        </dd>
        {ownerOf(row, lookNext) && (
          <>
            <dt style={{ color: T.textMuted }}>Owner</dt>
            <dd
              className="tw:truncate"
              style={{ color: T.text, margin: 0 }}
              title={lookNext ? (row.owner_email ?? undefined) : undefined}
            >
              {ownerOf(row, lookNext)}
            </dd>
          </>
        )}
        {fontName(row.swatches ? swatch(row.swatches, 'font_heading') : undefined) && (
          <>
            <dt style={{ color: T.textMuted }}>Headings</dt>
            <dd style={{ color: T.text, margin: 0 }}>
              {fontName(swatch(row.swatches ?? {}, 'font_heading'))}
            </dd>
          </>
        )}
        {fontName(row.swatches ? swatch(row.swatches, 'font_body') : undefined) && (
          <>
            <dt style={{ color: T.textMuted }}>Body text</dt>
            <dd style={{ color: T.text, margin: 0 }}>
              {fontName(swatch(row.swatches ?? {}, 'font_body'))}
            </dd>
          </>
        )}
        <dt style={{ color: T.textMuted }}>Updated</dt>
        <dd style={{ color: T.text, margin: 0 }} title={title}>
          {label}
        </dd>
      </dl>
      <GuideLink row={row} />
    </div>
  )
}

const SLUG_PATTERN = /^[a-z0-9][a-z0-9-]{1,39}$/

export const DESIGN_SYSTEM_PROMPT =
  'Build an Agnes design system from our brand guidelines and our codebase. Follow the artifact-publisher skill, create it with agnes design-system create, then push the bundle as a version with agnes design-system version <slug> bundle.json (POST /api/design-systems/{ref}/versions).'

export function slugFrom(name: string): string {
  return name
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9-]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 40)
}

export function NewDesignSystemPanel({
  open,
  onOpenChange,
  instanceName,
  submitting,
  error,
  onCreate,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  instanceName: string
  submitting: boolean
  error: string | null
  onCreate: (body: { slug: string; name: string; description: string | null }) => void
}) {
  const [name, setName] = useState('')
  const [slug, setSlug] = useState('')
  const [slugEdited, setSlugEdited] = useState(false)
  const [description, setDescription] = useState('')
  const effectiveSlug = slugEdited ? slug : slugFrom(name)
  const slugValid = SLUG_PATTERN.test(effectiveSlug)
  return (
    <SidePanel
      open={open}
      onOpenChange={onOpenChange}
      title="New design system"
      subtitle={`A design system is best built with an AI agent: Claude Code, Codex or the ${instanceName} chat. Give it your brand guidelines or your codebase and it drafts the tokens and components.`}
      footer={
        <span className="tw:flex tw:justify-end tw:gap-2">
          <Button type="button" variant="invisible" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            type="button"
            variant="primary"
            disabled={submitting}
            disabledReason={
              name.trim() === ''
                ? 'Enter a name.'
                : slugValid
                  ? undefined
                  : 'Enter a valid slug: lowercase letters, digits and hyphens.'
            }
            onClick={() =>
              onCreate({
                slug: effectiveSlug,
                name: name.trim(),
                description: description.trim() || null,
              })
            }
          >
            {submitting ? 'Creating…' : 'Create'}
          </Button>
        </span>
      }
    >
      <div className="tw:flex tw:flex-col tw:gap-4">
        <AgentPrompt prompt={DESIGN_SYSTEM_PROMPT} />
        <div className="tw:flex tw:flex-col tw:gap-1" style={{ paddingTop: 8 }}>
          <h3 className="tw:text-sm tw:font-semibold" style={{ color: T.text, margin: 0 }}>
            Or create an empty one
          </h3>
          <p className="tw:text-sm" style={{ color: T.textSecondary, margin: 0 }}>
            Give it a name. You publish its tokens and components as a first version afterwards.
          </p>
        </div>
        <FormGroup>
          <Label htmlFor="ds-new-name">Name</Label>
          <FormGroup.TextInput
            id="ds-new-name"
            placeholder="e.g. Quarterly report"
            autoComplete="off"
            value={name}
            onValueChange={setName}
          />
        </FormGroup>
        <FormGroup>
          <Label htmlFor="ds-new-slug">Short name for links</Label>
          <FormGroup.TextInput
            id="ds-new-slug"
            autoComplete="off"
            value={effectiveSlug}
            onValueChange={(value) => {
              setSlugEdited(true)
              setSlug(value)
            }}
          />
          <FormGroup.Help>
            {effectiveSlug && !slugValid
              ? 'Use 2 to 40 lower-case letters, digits and hyphens, starting with a letter or digit.'
              : 'Artifacts refer to the design system by this name. It cannot change later.'}
          </FormGroup.Help>
        </FormGroup>
        <FormGroup>
          <Label htmlFor="ds-new-description">Description (optional)</Label>
          <FormGroup.Textarea
            id="ds-new-description"
            value={description}
            onValueChange={setDescription}
          />
        </FormGroup>
        {error && (
          <FormGroup>
            <FormGroup.Error>{error}</FormGroup.Error>
          </FormGroup>
        )}
      </div>
    </SidePanel>
  )
}
