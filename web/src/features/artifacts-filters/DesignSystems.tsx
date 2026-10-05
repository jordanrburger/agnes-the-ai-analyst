import { Badge, Button, FormGroup, Label } from '@keboola/design'
import { ExternalLink } from '@keboola/design/icons'
import { useState } from 'react'
import { IndexBody, SidePanel, StateView, type Column } from '../../patterns'
import { T } from '../artifacts-preview/styles'
import { dateText } from './columns'

export interface DesignSystemRow {
  id: string
  slug?: string | null
  name?: string | null
  description?: string | null
  owner_email?: string | null
  guide_url?: string | null
  head_version?: number | null
  forked_from?: Record<string, unknown> | null
  updated_at?: string | null
}

export function matchesDesignSystem(row: DesignSystemRow, q: string | undefined): boolean {
  if (!q) return true
  const needle = q.trim().toLowerCase()
  return [row.name, row.slug, row.description].some((v) => v?.toLowerCase().includes(needle))
}

function NameCell({ row }: { row: DesignSystemRow }) {
  return (
    <div className="tw:flex tw:w-0 tw:flex-col tw:gap-0.5" style={{ minWidth: '100%' }}>
      <span className="tw:flex tw:min-w-0 tw:items-baseline tw:gap-2">
        <span className="tw:truncate tw:text-sm tw:font-semibold" style={{ color: T.text }}>
          {row.name || row.slug}
        </span>
        {row.slug && (
          <span className="tw:shrink-0 tw:font-mono tw:text-xs" style={{ color: T.textMuted }}>
            {row.slug}
          </span>
        )}
      </span>
      {row.description && (
        <span className="tw:line-clamp-1 tw:text-sm" style={{ color: T.textSecondary }}>
          {row.description}
        </span>
      )}
    </div>
  )
}

function VersionCell({ row }: { row: DesignSystemRow }) {
  return (
    <span className="tw:flex tw:items-center tw:gap-1.5">
      {row.head_version ? (
        <Badge color="gray-inverse">v{row.head_version}</Badge>
      ) : (
        <Badge color="amber-inverse">No version yet</Badge>
      )}
      {row.forked_from && <Badge color="gray-inverse">Forked</Badge>}
    </span>
  )
}

function GuideLink({ row }: { row: DesignSystemRow }) {
  if (!row.guide_url || !row.head_version) return null
  return (
    <a
      href={row.guide_url}
      target="_blank"
      rel="noopener noreferrer"
      className="tw:inline-flex tw:items-center tw:gap-1 tw:whitespace-nowrap tw:text-sm"
      style={{ color: T.link }}
      data-row-activate-ignore
    >
      Style guide
      <ExternalLink aria-hidden size={14} />
    </a>
  )
}

const COLUMNS: Column<DesignSystemRow>[] = [
  { id: 'name', header: 'Name', cell: (row) => <NameCell row={row} /> },
  {
    id: 'version',
    header: 'Version',
    cell: (row) => <VersionCell row={row} />,
    col: { width: '160px' },
  },
  {
    id: 'owner',
    header: 'Owner',
    cell: (row) => (
      <span className="tw:block tw:truncate tw:text-sm" title={row.owner_email ?? undefined}>
        {row.owner_email}
      </span>
    ),
    col: { width: '200px' },
  },
  {
    id: 'updated',
    header: 'Updated',
    cell: (row) => {
      const { label, title } = dateText(row.updated_at)
      return (
        <span className="tw:whitespace-nowrap tw:text-sm" title={title}>
          {label}
        </span>
      )
    },
    col: { width: '96px' },
  },
  {
    id: 'guide',
    header: <span className="tw:sr-only">Style guide</span>,
    cell: (row) => <GuideLink row={row} />,
    col: { width: '120px' },
  },
]

function DesignSystemCard({ row }: { row: DesignSystemRow }) {
  return (
    <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-1">
      <NameCell row={row} />
      <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-2 tw:text-xs">
        <VersionCell row={row} />
        <span style={{ color: T.textMuted }}>{row.owner_email}</span>
        <GuideLink row={row} />
      </span>
    </div>
  )
}

export function DesignSystemsList({
  rows,
  state,
  narrow,
  searching,
  onNew,
  onClearSearch,
}: {
  rows: DesignSystemRow[]
  state: 'loading' | 'failed' | 'ready'
  narrow: boolean
  searching: boolean
  onNew: () => void
  onClearSearch: () => void
}) {
  if (state === 'ready' && rows.length === 0)
    return searching ? (
      <StateView
        state="nothing_found"
        message="No design system matches this search."
        action={
          <Button type="button" variant="outline" size="small" onClick={onClearSearch}>
            Clear search
          </Button>
        }
      />
    ) : (
      <StateView
        state="empty"
        message="No design systems yet. Create one, then publish its first version with agnes design-system version."
        action={
          <Button type="button" variant="primary" size="small" onClick={onNew}>
            New design system
          </Button>
        }
      />
    )
  return (
    <IndexBody<DesignSystemRow>
      columns={COLUMNS}
      rows={rows}
      rowKey={(row) => row.id}
      state={state}
      messages={{
        loading: 'Loading design systems…',
        empty: '',
        failed: 'The design systems could not be loaded.',
      }}
      view={narrow ? 'cards' : 'table'}
      card={(row) => <DesignSystemCard row={row} />}
    />
  )
}

const SLUG_PATTERN = /^[a-z0-9][a-z0-9-]{1,39}$/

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
  submitting,
  error,
  onCreate,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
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
  const canCreate = name.trim() !== '' && slugValid && !submitting
  return (
    <SidePanel
      open={open}
      onOpenChange={onOpenChange}
      title="New design system"
      subtitle="Give it a name. You publish its tokens and components as a first version afterwards."
      footer={
        <span className="tw:flex tw:justify-end tw:gap-2">
          <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            type="button"
            variant="primary"
            disabled={!canCreate}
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
