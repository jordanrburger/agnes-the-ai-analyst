import { Badge, Button, DropdownMenu, Tooltip, TooltipProvider } from '@keboola/design'
import { ChevronDown, Pencil } from '@keboola/design/icons'
import { AppLink, KindTile, relativeAgo, StatusMark, type OverflowMenuItem } from '../../patterns'
import type { ArtifactView, VersionRow, ViewerContext } from './api'

export function at(level: string | undefined, required: 'contribute' | 'manage' | 'owner') {
  const order = ['read', 'contribute', 'manage', 'owner', 'admin']
  return order.indexOf(level ?? '') >= order.indexOf(required)
}

export function readerHides(
  artifact: Pick<ArtifactView, 'reader_menu_hidden'> | null | undefined,
  level: string | undefined,
): ReadonlySet<string> {
  if (!artifact || at(level, 'manage')) return new Set()
  return new Set(artifact.reader_menu_hidden ?? [])
}

export function Marks({ artifact }: { artifact: ArtifactView }) {
  if (artifact.status === 'trashed') return <StatusMark tone="unavailable" />
  const live = (artifact.data_mode ?? 'none') !== 'none'
  return (
    <>
      {artifact.status === 'draft' && <StatusMark tone="draft" />}
      {artifact.status === 'final' && <StatusMark tone="ready" label="Final" />}
      {live && (
        <TooltipProvider>
          <Tooltip
            tooltip="Numbers come from live data when the page opens."
            placement="bottom"
            triggerAsChild
          >
            <span>
              <Badge variant="pill" color="cyan-inverse">
                Live data
              </Badge>
            </span>
          </Tooltip>
        </TooltipProvider>
      )}
    </>
  )
}

export function VersionChip({
  versions,
  head,
  showing,
  fresh,
  onPick,
}: {
  versions: VersionRow[]
  head: number | null
  showing: number | null
  fresh: boolean
  onPick: (n: number) => void
}) {
  if (showing === null || versions.length < 2) return null
  const sorted = [...versions].sort((a, b) => b.number - a.number)
  return (
    <DropdownMenu>
      <DropdownMenu.Trigger asChild>
        <Button
          type="button"
          variant="invisible"
          size="small"
          aria-label={`Version ${showing}${showing === head ? ', the latest' : ', an older version'}. Pick another version`}
        >
          {fresh && showing === head && (
            <span className="tw:sr-only">New since you last looked.</span>
          )}
          Version {showing}
          {showing === head ? '' : ' · older'}
          <ChevronDown aria-hidden size={14} />
        </Button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Content align="start">
        {sorted.map((v) => (
          <DropdownMenu.Item key={v.number} onSelect={() => onPick(v.number)}>
            {[
              `Version ${v.number}${v.number === head ? ' (latest)' : ''}`,
              v.note?.trim(),
              v.author_name,
              versionWhen(v),
            ]
              .filter(Boolean)
              .join(' · ')}
          </DropdownMenu.Item>
        ))}
      </DropdownMenu.Content>
    </DropdownMenu>
  )
}

export function versionWhen(v: VersionRow): string {
  const iso = v.finalized_at ?? v.reserved_at ?? null
  return iso ? relativeAgo(String(iso)) : ''
}

export function editLabel(edit: NonNullable<ViewerContext['edit']>, brand: string): string {
  if (edit.state === 'final') return 'Reopen as draft to edit'
  if (edit.route === 'agnes') return `Edit with ${brand}`
  return edit.draft_saved_at ? 'Continue editing' : 'Edit'
}

export function editHint(edit: NonNullable<ViewerContext['edit']>, brand: string): string {
  if (edit.state === 'final')
    return 'It’s Final. Settings opens where you can reopen it as a draft.'
  if (edit.route === 'agnes')
    return `This page is edited with ${brand}${edit.reason ? ` because ${edit.reason}` : ''}.`
  if (edit.draft_saved_at)
    return `Pick up where you left off. Last saved ${relativeAgo(edit.draft_saved_at)}; only you see it until you publish.`
  return 'Open it in the editor. Your changes stay private until you publish.'
}

export function EditTool({
  edit,
  brand,
  busy,
  onEdit,
  onReopen,
}: {
  edit: ViewerContext['edit'] | undefined
  brand: string
  busy: boolean
  onEdit: () => void
  onReopen: () => void
}) {
  if (!edit) return null
  const label = editLabel(edit, brand)
  const content = (
    <>
      <Pencil aria-hidden size={14} />
      {busy ? 'Opening…' : label}
    </>
  )
  const agnes = edit.state === 'edit' && edit.route === 'agnes' && edit.agnes_url
  return (
    <TooltipProvider>
      <Tooltip tooltip={editHint(edit, brand)} placement="bottom" triggerAsChild>
        {agnes ? (
          <Button variant="invisible" size="small" asChild>
            <AppLink href={edit.agnes_url!}>{content}</AppLink>
          </Button>
        ) : (
          <Button
            type="button"
            variant="invisible"
            size="small"
            aria-busy={busy || undefined}
            onClick={() => {
              if (busy) return
              if (edit.state === 'final') onReopen()
              else onEdit()
            }}
          >
            {content}
          </Button>
        )}
      </Tooltip>
    </TooltipProvider>
  )
}

export function Lead() {
  return <KindTile kind="page" size={20} />
}

export interface MenuHandlers {
  edit?: OverflowMenuItem
  copy: (text: string, what: string) => void
  watch: () => void
  settings: () => void
  rename: () => void
  rotate: () => void
  setPassword: () => void
  clearPassword: () => void
  trash: () => void
  purge: () => void
}

export function viewerMenu(
  artifact: ArtifactView,
  viewer: ViewerContext | null | undefined,
  on: MenuHandlers,
): OverflowMenuItem[] {
  const level = viewer?.level
  const manage = at(level, 'manage')
  const owner = at(level, 'owner')
  const trashed = artifact.status === 'trashed'
  const hides = readerHides(artifact, level)
  const items: OverflowMenuItem[] = []
  if (on.edit && !trashed) items.push(on.edit)
  if (artifact.url && !trashed) {
    items.push({
      label: 'Open in new tab',
      href: artifact.url,
      external: true,
      separator: items.length > 0,
    })
    if (!hides.has('copy_link')) {
      items.push({ label: 'Copy link', onSelect: () => on.copy(artifact.url!, 'Link') })
      const more: OverflowMenuItem[] = []
      if (!hides.has('comment'))
        more.push({
          label: 'Review link',
          onSelect: () => on.copy(artifact.review_url ?? artifact.url!, 'Review link'),
        })
      if (!hides.has('present') && artifact.presentation !== 'off')
        more.push({
          label: 'Presentation link',
          onSelect: () => on.copy(`${artifact.url}#present`, 'Presentation link'),
        })
      if (artifact.raw_url)
        more.push({ label: 'Raw link', onSelect: () => on.copy(artifact.raw_url!, 'Raw link') })
      if (more.length) items.push({ label: 'Copy another link', items: more })
    }
  }
  if (!trashed) items.push({ label: 'Watch…', onSelect: on.watch, separator: items.length > 0 })
  items.push({ label: 'Settings…', onSelect: on.settings, separator: trashed && items.length > 0 })
  if (manage && !trashed) items.push({ label: 'Rename…', onSelect: on.rename })
  if (owner && artifact.url && !trashed) {
    const link: OverflowMenuItem[] = [{ label: 'Rotate link…', onSelect: on.rotate }]
    if (artifact.has_password) {
      if (artifact.visibility === 'public')
        link.push({ label: 'Change password…', onSelect: on.setPassword })
      link.push({ label: 'Clear password', onSelect: on.clearPassword })
    } else if (artifact.visibility === 'public') {
      link.push({ label: 'Set password…', onSelect: on.setPassword })
    }
    items.push({ label: 'Link and password', items: link })
  }
  if (manage && !trashed)
    items.push({ label: 'Move to trash', onSelect: on.trash, danger: true, separator: true })
  if (owner && trashed)
    items.push({ label: 'Purge permanently', onSelect: on.purge, danger: true, separator: true })
  return items
}
