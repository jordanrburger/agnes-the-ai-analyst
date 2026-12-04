import { Badge, Button, Tooltip, TooltipProvider } from '@keboola/design'
import { DropdownMenu } from '../../patterns/DropdownMenu'
import { Check, ChevronDown, Globe, Lock, Pencil, Users } from '@keboola/design/icons'
import {
  AccessCell,
  AppLink,
  KindTile,
  pluralize,
  relativeAgo,
  sharingLabel,
  sharingTooltip,
  StatusMark,
  type OverflowMenuItem,
  type SharingLevel,
} from '../../patterns'
import type { ReactNode } from 'react'
import type { ArtifactView, VersionRow, ViewerContext } from './api'
import { sheetEditorPath } from '../artifact-sheet/api'

export function at(level: string | undefined, required: 'contribute' | 'manage' | 'owner') {
  const order = ['read', 'contribute', 'manage', 'owner', 'admin']
  return order.indexOf(level ?? '') >= order.indexOf(required)
}

export function viewerGuestsEnabled(
  page: { guests_enabled?: boolean | null } | null | undefined,
  level: string | undefined,
  trashed: boolean,
): boolean {
  return page?.guests_enabled === true && at(level, 'manage') && !trashed
}

export function readerHides(
  artifact: Pick<ArtifactView, 'reader_menu_hidden'> | null | undefined,
  level: string | undefined,
): ReadonlySet<string> {
  if (!artifact || at(level, 'manage')) return new Set()
  return new Set(artifact.reader_menu_hidden ?? [])
}

export interface StatusActions {
  setStatus: (status: 'draft' | 'final') => void
  openReviewDate: () => void
  validUntil: string | null
}

export function StatusControl({
  artifact,
  actions,
}: {
  artifact: ArtifactView
  actions: StatusActions
}) {
  const final = artifact.status === 'final'
  const label = final ? 'Final' : 'Draft'
  return (
    <DropdownMenu>
      <DropdownMenu.Trigger asChild>
        <Button
          type="button"
          variant="invisible"
          size="small"
          aria-label={`Status: ${label}. Change status`}
        >
          <StatusMark tone={final ? 'ready' : 'draft'} label={label} />
          <ChevronDown aria-hidden size={14} />
        </Button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Content align="start">
        <DropdownMenu.Item onSelect={() => final && actions.setStatus('draft')}>
          <span className="tw:flex tw:flex-col">
            <span>{final ? 'Reopen as draft' : 'Draft'}</span>
            <span className="tw:text-xs tw:text-neutral-500">
              Work in progress. Readers see a Draft mark when they open it.
            </span>
          </span>
          {!final && <Check aria-hidden size={14} />}
        </DropdownMenu.Item>
        <DropdownMenu.Item onSelect={() => !final && actions.setStatus('final')}>
          <span className="tw:flex tw:flex-col">
            <span>{final ? 'Final' : 'Mark as final'}</span>
            <span className="tw:text-xs tw:text-neutral-500">
              The agreed version. Readers see it marked Final.
            </span>
          </span>
          {final && <Check aria-hidden size={14} />}
        </DropdownMenu.Item>
        <DropdownMenu.Separator />
        <DropdownMenu.Item onSelect={actions.openReviewDate}>
          {final && actions.validUntil
            ? `Valid until ${actions.validUntil}…`
            : 'Set a review date…'}
        </DropdownMenu.Item>
      </DropdownMenu.Content>
    </DropdownMenu>
  )
}

export function Marks({
  artifact,
  sharing,
  publicLinks,
  instanceName,
  reader = false,
  status,
  data,
  designFallback = false,
  space = false,
  brain,
}: {
  artifact: ArtifactView
  sharing: boolean
  publicLinks: boolean
  instanceName: string
  reader?: boolean
  status?: StatusActions
  data?: ReactNode
  designFallback?: boolean
  space?: boolean
  brain?: ReactNode
}) {
  if (artifact.status === 'trashed') return <StatusMark tone="unavailable" />
  const live = (artifact.data_mode ?? 'none') !== 'none'
  const control =
    status && !reader && (artifact.status === 'draft' || artifact.status === 'final')
      ? status
      : undefined
  return (
    <>
      {space ? null : control ? (
        <StatusControl artifact={artifact} actions={control} />
      ) : (
        <>
          {artifact.status === 'draft' && <StatusMark tone="draft" />}
          {artifact.status === 'final' && <StatusMark tone="ready" label="Final" />}
        </>
      )}
      {artifact.status === 'final' && brain}
      {designFallback && (
        <TooltipProvider>
          <Tooltip
            tooltip={
              reader
                ? 'This document uses a design system that does not exist on this instance, so it is shown in a default look.'
                : 'This document uses a design system that does not exist on this instance, so it is shown in a default look. Import or create that design system here, then publish the document again with it.'
            }
            placement="bottom"
            triggerAsChild
          >
            <span>
              <StatusMark tone="needs-you" label="Default look" />
            </span>
          </Tooltip>
        </TooltipProvider>
      )}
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
      {live && data}
      {sharing && !(reader && sharingOf(artifact, publicLinks).level === 'everyone') && (
        <SharingMark artifact={artifact} publicLinks={publicLinks} instanceName={instanceName} />
      )}
    </>
  )
}

function sharingOf(artifact: ArtifactView, publicLinks: boolean) {
  const sharing = artifact.viewer?.sharing
  const level: SharingLevel = sharing
    ? sharing.level
    : artifact.visibility === 'public' && publicLinks
      ? 'public'
      : artifact.instance_audience === 'everyone'
        ? 'everyone'
        : 'groups'
  return {
    level,
    groups: { names: sharing?.groups ?? [] },
    people: sharing ? (sharing.people ?? null) : 0,
  }
}

export function onlyOwnerCanOpen(artifact: ArtifactView, publicLinks: boolean): boolean {
  const { level, people } = sharingOf(artifact, publicLinks)
  return level === 'private' && !people
}

function peopleWord(count: number): string {
  return pluralize(count, 'person', 'people')
}

export function artifactAccessLabel(
  level: SharingLevel,
  names: readonly string[],
  people: number | null,
): string {
  if (level !== 'groups') return sharingLabel(level)
  const direct = people ?? 0
  if (names.length === 0) return direct > 0 ? peopleWord(direct) : 'People and groups'
  if (direct === 0) return sharingLabel(level, { names })
  if (names.length === 1) return `${names[0]} +${peopleWord(direct)}`
  return `${pluralize(names.length, 'group')}, ${peopleWord(direct)}`
}

function listed(names: readonly string[]): string {
  return names.length < 2
    ? (names[0] ?? '')
    : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`
}

export function artifactAccessTooltip(
  level: SharingLevel,
  names: readonly string[],
  people: number | null,
  instanceName: string,
): string {
  if (level !== 'groups') return sharingTooltip(level, { instanceName })
  if (names.length === 0)
    return people
      ? `Shared with ${peopleWord(people)}.`
      : 'Only the people and groups it is shared with can open it.'
  if (people === null)
    return `Members of ${listed(names)} and anyone else it’s shared with can open it.`
  if (people === 0) return `Only members of ${listed(names)} can open it.`
  const others = pluralize(people, 'other person', 'other people')
  return names.length === 1
    ? `Only members of ${names[0]} and ${others} can open it.`
    : `Only members of ${listed(names)}, plus ${others}, can open it.`
}

const SHARE_ICONS = { private: Lock, groups: Users, everyone: Globe, public: Globe } as const

export function ShareButton({
  artifact,
  publicLinks,
  instanceName,
  onClick,
}: {
  artifact: ArtifactView
  publicLinks: boolean
  instanceName: string
  onClick: () => void
}) {
  const { level, groups, people } = sharingOf(artifact, publicLinks)
  const Icon = SHARE_ICONS[level]
  const now = `${artifactAccessLabel(level, groups.names, people)}. ${artifactAccessTooltip(level, groups.names, people, instanceName)}`
  return (
    <TooltipProvider>
      <Tooltip tooltip={now} placement="bottom" triggerAsChild>
        <Button size="small" variant="invisible" onClick={onClick} aria-label={`Share. ${now}`}>
          <Icon aria-hidden size={14} />
          <span className="record-bar__label">Share</span>
        </Button>
      </Tooltip>
    </TooltipProvider>
  )
}

function SharingMark({
  artifact,
  publicLinks,
  instanceName,
}: {
  artifact: ArtifactView
  publicLinks: boolean
  instanceName: string
}) {
  const { level, groups, people } = sharingOf(artifact, publicLinks)
  return (
    <TooltipProvider>
      <AccessCell
        size="header"
        level={level}
        label={artifactAccessLabel(level, groups.names, people)}
        tooltip={artifactAccessTooltip(level, groups.names, people, instanceName)}
      />
    </TooltipProvider>
  )
}

export function VersionChip({
  versions,
  head,
  showing,
  readerVersion = null,
  fresh,
  onPick,
  onCompare,
  onAll,
  onCopyLink,
}: {
  versions: VersionRow[]
  head: number | null
  showing: number | null
  readerVersion?: number | null
  fresh: boolean
  onPick: (n: number) => void
  onCompare: (from: number, to: number) => void
  onAll: () => void
  onCopyLink?: (n: number) => void
}) {
  if (showing === null || versions.length < 2) return null
  const sorted = [...versions].sort((a, b) => b.number - a.number)
  const behind = readerVersion !== null && readerVersion !== head
  const latest = head !== null && (sorted[0]?.number ?? head) <= head ? head : null
  return (
    <DropdownMenu>
      <DropdownMenu.Trigger asChild>
        <Button
          type="button"
          variant="invisible"
          size="small"
          aria-label={`Version ${showing}${showing === latest ? ', the latest' : showing === head ? '' : head !== null && showing < head ? ', an older version' : ', a newer version'}${behind ? `. Readers see v${readerVersion}` : ''}. Pick another version`}
        >
          {fresh && showing === head && (
            <span className="tw:sr-only">New since you last looked.</span>
          )}
          Version {showing}
          {head !== null && showing < head ? ' · older' : ''}
          {behind && ` · Readers see v${readerVersion}`}
          <ChevronDown aria-hidden size={14} />
        </Button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Content align="start">
        {sorted.map((v) => (
          <DropdownMenu.Item key={v.number} onSelect={() => onPick(v.number)}>
            {[
              `Version ${v.number}${v.number === latest ? ' (latest)' : ''}`,
              behind && v.number === readerVersion ? 'Readers see this version' : null,
              v.note?.trim(),
              v.author_name,
              versionWhen(v),
            ]
              .filter(Boolean)
              .join(' · ')}
          </DropdownMenu.Item>
        ))}
        <DropdownMenu.Separator />
        <DropdownMenu.Item onSelect={() => onCompare(...comparePair(sorted, showing))}>
          Compare versions…
        </DropdownMenu.Item>
        <DropdownMenu.Item onSelect={onAll}>All versions…</DropdownMenu.Item>
        {onCopyLink && showing !== head && (
          <DropdownMenu.Item onSelect={() => onCopyLink(showing)}>
            {`Copy link to v${showing}`}
          </DropdownMenu.Item>
        )}
      </DropdownMenu.Content>
    </DropdownMenu>
  )
}

export function comparePair(sorted: VersionRow[], showing: number): [number, number] {
  const below = sorted.find((v) => v.number < showing)
  if (below) return [below.number, showing]
  const above = [...sorted].reverse().find((v) => v.number > showing)
  return [showing, above?.number ?? showing]
}

export function versionWhen(v: VersionRow): string {
  const iso = v.finalized_at ?? v.reserved_at ?? null
  return iso ? relativeAgo(String(iso)) : ''
}

export function editLabel(edit: NonNullable<ViewerContext['edit']>, brand: string): string {
  if (edit.state === 'final') return 'Reopen as draft to edit'
  if (edit.route === 'agnes') return `Edit with ${brand}`
  if (edit.route === 'sheet') return 'Edit sheet'
  return edit.draft_saved_at ? 'Continue editing' : 'Edit'
}

export function editHint(edit: NonNullable<ViewerContext['edit']>, brand: string): string {
  if (edit.state === 'final')
    return 'It’s Final. Settings opens where you can reopen it as a draft.'
  if (edit.route === 'agnes')
    return `This page is edited with ${brand}${edit.reason ? ` because ${edit.reason}` : ''}.`
  if (edit.route === 'sheet') return 'Open the Sheet editor.'
  if (edit.draft_saved_at)
    return `Pick up where you left off. Last saved ${relativeAgo(edit.draft_saved_at)}; only you see it until you publish.`
  return 'Open it in the editor. Your changes stay private until you publish.'
}

export function editHref(
  edit: NonNullable<ViewerContext['edit']>,
  artifactId: string,
): string | null {
  if (edit.state !== 'edit') return null
  if (edit.route === 'agnes') return edit.agnes_url ?? null
  if (edit.route === 'sheet') return sheetEditorPath(artifactId)
  return null
}

export function editToolShown(
  edit: ViewerContext['edit'] | undefined,
  agnesPanel: boolean,
): boolean {
  if (!edit) return false
  return !(agnesPanel && edit.state === 'edit' && edit.route === 'agnes')
}

export function EditTool({
  edit,
  artifactId,
  brand,
  busy,
  onEdit,
  onReopen,
}: {
  edit: ViewerContext['edit'] | undefined
  artifactId: string
  brand: string
  busy: boolean
  onEdit: () => void
  onReopen: () => void
}) {
  if (!edit) return null
  const label = editLabel(edit, brand)
  const hint = editHint(edit, brand)
  const content = (
    <>
      <Pencil aria-hidden size={14} />
      {busy ? 'Opening…' : label}
    </>
  )
  const href = editHref(edit, artifactId)
  return (
    <TooltipProvider>
      <Tooltip tooltip={hint} placement="bottom" triggerAsChild>
        {href ? (
          <Button variant="invisible" size="small" asChild>
            <AppLink href={href}>{content}</AppLink>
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

export function Lead({ space = false }: { space?: boolean }) {
  return <KindTile kind={space ? 'folder' : 'page'} size={20} />
}

export interface MenuHandlers {
  edit?: OverflowMenuItem
  learnedHref?: string
  editInMenu?: boolean
  shownUrl?: string | null
  versionLink?: { number: number; href: string | null } | null
  newTabHref?: string
  printUrl?: string | null
  chatHref?: string | null
  presentUrl?: string | null
  narrow: boolean
  present?: () => void
  cursor?: OverflowMenuItem
  brand: string
  copy: (text: string, what: string, title?: string | null) => void
  watch: () => void
  settings: () => void
  offer?: { open: () => void; review: () => void; waiting: boolean }
  space?: { isSpace: boolean; open: () => void }
  rename: () => void
  versions?: () => void
  status?: OverflowMenuItem
  xlsxVersion?: number | null
  removeFromBrain?: () => void
  rotate: () => void
  setPassword: () => void
  clearPassword: () => void
  trash: () => void
  purge: () => void
}

export function aiHandover(artifact: ArtifactView, brand: string): string {
  const origin = new URL(artifact.url!).origin
  const article = /^[aeiou]/i.test(brand) ? 'an' : 'a'
  return [
    artifact.title ? `${artifact.title}\n${artifact.url}` : artifact.url,
    `This is ${article} ${brand} artifact. Read ${origin}/context first to learn how to read it and leave comments; ${origin}/llms.txt is a plain-language orientation.`,
  ].join('\n\n')
}

export function ownLink(
  artifact: ArtifactView,
  shownUrl?: string | null,
): { href: string; own: boolean } {
  const base = String(artifact.url ?? '').replace(/\/+$/, '')
  const shown = (shownUrl || artifact.url || '').replace(/\/v\/\d+\/?$/, '')
  const own = shown.replace(/\/+$/, '') === base
  return { href: own && artifact.share_url ? artifact.share_url : shown, own }
}

export function screenLink(url: string): string {
  const link = new URL(url)
  link.searchParams.set('refresh', 'auto')
  return link.toString()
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
  const live = !!artifact.url && !trashed
  const edit: OverflowMenuItem[] =
    on.edit && (on.narrow || on.editInMenu) && !trashed ? [on.edit] : []
  const view: OverflowMenuItem[] = []
  if (live && on.newTabHref && on.narrow)
    view.push({ label: 'Open full page', href: on.newTabHref, external: true })
  if (live && on.present) view.push({ label: 'Present', onSelect: on.present })
  if (on.learnedHref && !trashed)
    view.push({ label: 'What the Brain learned', href: on.learnedHref })
  if (on.versions && !hides.has('versions'))
    view.push({ label: 'All versions…', onSelect: on.versions })
  if (live && on.cursor) view.push(on.cursor)
  if (live && viewer?.numbers)
    view.push({ label: 'Check numbers', href: `${artifact.url}/numbers`, external: true })
  if (live && on.printUrl) view.push({ label: 'Print…', href: on.printUrl, external: true })
  if (live && !hides.has('markdown'))
    view.push({
      label: 'Download Markdown',
      href: viewer
        ? `/api/artifacts/${encodeURIComponent(artifact.id)}/markdown`
        : `${artifact.url}/export/markdown`,
      external: true,
    })
  if (live && artifact.content_kind === 'sheet' && !hides.has('xlsx'))
    view.push({
      label: 'Download xlsx',
      href: `${artifact.url}/sheet.xlsx${on.xlsxVersion ? `?v=${on.xlsxVersion}` : ''}`,
      external: true,
    })
  const share: OverflowMenuItem[] = []
  if (live) {
    if (!hides.has('copy_link')) {
      const link = ownLink(artifact, on.shownUrl)
      share.push({
        label: 'Copy link',
        onSelect: () =>
          link.own ? on.copy(link.href, 'Link', artifact.title) : on.copy(link.href, 'Link'),
      })
      const pinned = on.versionLink
      if (pinned?.href)
        share.push({
          label: `Copy link to v${pinned.number}`,
          onSelect: () => on.copy(pinned.href!, `Link to v${pinned.number}`),
        })
    }
    const more: OverflowMenuItem[] = []
    if (artifact.review_url && !hides.has('comment')) {
      more.push({
        label: 'Copy review link',
        onSelect: () => on.copy(artifact.review_url!, 'Review link'),
      })
    }
    if (!hides.has('present') && artifact.presentation !== 'off')
      more.push({
        label: 'Copy presentation link',
        onSelect: () => on.copy(`${on.presentUrl || artifact.url}#present`, 'Presentation link'),
      })
    if (artifact.raw_url)
      more.push({ label: 'Copy raw link', onSelect: () => on.copy(artifact.raw_url!, 'Raw link') })
    if (!hides.has('copy_link'))
      more.push({
        label: 'Copy link for a screen',
        onSelect: () => on.copy(screenLink(artifact.url!), 'Link for a screen'),
      })
    if (more.length) share.push({ label: 'More links', items: more })
    if (!hides.has('copy_for_ai'))
      share.push({
        label: 'Copy for an AI assistant',
        onSelect: () => on.copy(aiHandover(artifact, on.brand), 'Text for your assistant'),
      })
    if (on.chatHref && !hides.has('chat'))
      share.push({ label: `Open in ${on.brand} chat`, href: on.chatHref })
  }
  const manageItems: OverflowMenuItem[] = []
  if (!trashed) manageItems.push({ label: 'Watch…', onSelect: on.watch })
  if (on.status && !trashed) manageItems.push(on.status)
  if (manage && !trashed) manageItems.push({ label: 'Rename…', onSelect: on.rename })
  manageItems.push({
    label: manage ? 'Settings…' : 'Details…',
    onSelect: on.settings,
  })
  if (!trashed && on.offer)
    manageItems.push(
      on.offer.waiting
        ? { label: 'Ownership offer waiting…', onSelect: on.offer.review }
        : { label: 'Make owner…', onSelect: on.offer.open },
    )
  if (manage && !trashed && on.space)
    manageItems.push({
      label: on.space.isSpace ? 'Space settings…' : 'Use as space homepage…',
      onSelect: on.space.open,
    })
  if (!trashed && on.removeFromBrain)
    manageItems.push({ label: 'Remove from the Brain', onSelect: on.removeFromBrain })
  if (owner && live) {
    const link: OverflowMenuItem[] = [{ label: 'Reset link…', onSelect: on.rotate }]
    if (artifact.has_password) {
      if (artifact.visibility === 'public')
        link.push({ label: 'Change password…', onSelect: on.setPassword })
      link.push({ label: 'Clear password', onSelect: on.clearPassword })
    } else if (artifact.visibility === 'public') {
      link.push({ label: 'Set password…', onSelect: on.setPassword })
    }
    manageItems.push(
      link.length > 1
        ? { label: 'Link and password', items: link }
        : { label: 'Reset link…', onSelect: on.rotate },
    )
  }
  const help: OverflowMenuItem[] =
    live && !hides.has('about')
      ? [
          {
            label: 'About artifacts',
            href: `${new URL(artifact.url!).origin}/llms.txt`,
            external: true,
          },
        ]
      : []
  const danger: OverflowMenuItem[] = []
  if (manage && !trashed) danger.push({ label: 'Move to trash', onSelect: on.trash, danger: true })
  if (owner && trashed)
    danger.push({ label: 'Purge permanently', onSelect: on.purge, danger: true })
  return [edit, view, share, manageItems, help, danger]
    .filter((group) => group.length > 0)
    .flatMap((group, g) =>
      group.map((item, k) => (g > 0 && k === 0 ? { ...item, separator: true } : item)),
    )
}
