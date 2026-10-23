import { Badge, Button, DropdownMenu, Tooltip, TooltipProvider } from '@keboola/design'
import { ChevronDown, Sparkles } from '@keboola/design/icons'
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
  if (showing === null) return null
  const sorted = [...versions].sort((a, b) => b.number - a.number)
  return (
    <DropdownMenu>
      <DropdownMenu.Trigger asChild>
        <Button
          type="button"
          variant="secondary"
          aria-label={`Version ${showing}${showing === head ? ', the current version' : ''}. Pick another version`}
        >
          {fresh && showing === head && (
            <span className="tw:sr-only">New since you last looked.</span>
          )}
          v{showing}
          {showing === head ? ' · current' : ''}
          <ChevronDown aria-hidden size={14} />
        </Button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Content align="start">
        {sorted.map((v) => (
          <DropdownMenu.Item key={v.number} onSelect={() => onPick(v.number)}>
            {[
              `v${v.number}${v.number === head ? ' (current)' : ''}`,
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

export function AskButton({ href }: { href: string }) {
  return (
    <Button variant="secondary" asChild>
      <AppLink href={href}>
        <Sparkles aria-hidden size={15} />
        Ask Agnes
      </AppLink>
    </Button>
  )
}

export function Lead() {
  return <KindTile kind="page" size={28} />
}

export interface MenuHandlers {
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
  if (artifact.url && !trashed) {
    items.push({ label: 'Open in new tab', href: artifact.url, external: true })
    if (!hides.has('copy_link')) {
      items.push({ label: 'Copy link', onSelect: () => on.copy(artifact.url!, 'Link') })
      if (!hides.has('comment'))
        items.push({
          label: 'Copy review link',
          onSelect: () => on.copy(artifact.review_url ?? artifact.url!, 'Review link'),
        })
      if (!hides.has('present') && artifact.presentation !== 'off')
        items.push({
          label: 'Copy presentation link',
          onSelect: () => on.copy(`${artifact.url}#present`, 'Presentation link'),
        })
      if (artifact.raw_url)
        items.push({
          label: 'Copy raw link',
          onSelect: () => on.copy(artifact.raw_url!, 'Raw link'),
        })
    }
  }
  if (!trashed) items.push({ label: 'Watch…', onSelect: on.watch, separator: items.length > 0 })
  items.push({ label: 'Settings…', onSelect: on.settings, separator: trashed && items.length > 0 })
  if (manage && !trashed) items.push({ label: 'Rename…', onSelect: on.rename })
  if (owner && artifact.url && !trashed) {
    items.push({ label: 'Rotate link', onSelect: on.rotate, separator: true })
    if (artifact.has_password) {
      if (artifact.visibility === 'public')
        items.push({ label: 'Change password', onSelect: on.setPassword })
      items.push({ label: 'Clear password', onSelect: on.clearPassword })
    } else if (artifact.visibility === 'public') {
      items.push({ label: 'Set password', onSelect: on.setPassword })
    }
  }
  if (manage && !trashed)
    items.push({ label: 'Move to trash', onSelect: on.trash, danger: true, separator: true })
  if (owner && trashed)
    items.push({ label: 'Purge permanently', onSelect: on.purge, danger: true, separator: true })
  return items
}
