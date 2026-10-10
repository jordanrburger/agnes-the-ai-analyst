import { Badge, Button, Card, FormGroup, Label } from '@keboola/design'
import { ExternalLink } from '@keboola/design/icons'
import { useState } from 'react'
import { SidePanel, StateView } from '../../patterns'
import { AgentPrompt } from './AgentPrompt'
import { T } from './styles'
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

function DesignSystemCard({ row }: { row: DesignSystemRow }) {
  const { label, title } = dateText(row.updated_at)
  return (
    <Card bordered padding="medium" className="tw:flex tw:h-full tw:flex-col tw:gap-3">
      <div className="tw:flex tw:items-start tw:justify-between tw:gap-3">
        <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-1">
          <h2 className="tw:text-base tw:font-semibold" style={{ color: T.text, margin: 0 }}>
            {row.name || row.slug}
          </h2>
          <span className="tw:truncate tw:text-xs" style={{ color: T.textMuted }}>
            {row.slug && <span className="tw:font-mono">{row.slug}</span>}
            {row.slug && ' · '}
            <span title={title}>Updated {label}</span>
          </span>
        </div>
        <VersionCell row={row} />
      </div>
      {row.description && (
        <p className="tw:line-clamp-2 tw:text-sm" style={{ color: T.textSecondary, margin: 0 }}>
          {row.description}
        </p>
      )}
      <div
        className="tw:mt-auto tw:flex tw:items-center tw:justify-between tw:gap-3 tw:pt-3 tw:text-xs"
        style={{ color: T.textMuted, borderTop: `1px solid ${T.borderLight}` }}
      >
        <span className="tw:min-w-0 tw:truncate" title={row.owner_email ?? undefined}>
          {row.owner_email}
        </span>
        <GuideLink row={row} />
      </div>
    </Card>
  )
}

export function DesignSystemsList({
  rows,
  state,
  narrow,
  searching,
  canAddStarters,
  onNew,
  onClearSearch,
}: {
  rows: DesignSystemRow[]
  state: 'loading' | 'failed' | 'ready'
  narrow: boolean
  searching: boolean
  canAddStarters: boolean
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
    <div
      className="tw:grid tw:gap-4"
      style={{ gridTemplateColumns: narrow ? '1fr' : 'repeat(auto-fill, minmax(280px, 1fr))' }}
    >
      {rows.map((row) => (
        <DesignSystemCard key={row.id} row={row} />
      ))}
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
  const canCreate = name.trim() !== '' && slugValid && !submitting
  return (
    <SidePanel
      open={open}
      onOpenChange={onOpenChange}
      title="New design system"
      subtitle={`A design system is best built with an AI agent: Claude Code, Codex or the ${instanceName} chat. Give it your brand guidelines or your codebase and it drafts the tokens and components.`}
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
        <AgentPrompt prompt={DESIGN_SYSTEM_PROMPT} />
        <div className="tw:flex tw:flex-col tw:gap-1 tw:pt-2">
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
