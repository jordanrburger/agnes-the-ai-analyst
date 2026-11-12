import { Button, DropdownMenu, TextInput, ToggleGroup } from '@keboola/design'
import {
  ArrowLeftIcon,
  DownloadIcon,
  EyeIcon,
  MessageSquareIcon,
  MoreHorizontalIcon,
  SendIcon,
  Trash2Icon,
} from '@keboola/design/icons'
import type { ReactNode } from 'react'
import { IconButton } from '../../patterns'
import { pluralWord } from '../../patterns/pluralize'
import type { SaveStatus } from './autosave'
import type { EditorMode } from './frontMatter'

const STATUS_WORDS: Record<SaveStatus['state'], string> = {
  saved: 'Saved privately',
  unsaved: 'Unsaved changes',
  saving: 'Saving…',
  offline: 'Offline, kept on this device',
  failed: 'Save failed',
  conflict: 'Changed elsewhere',
}

export function statusWord(status: SaveStatus): string {
  if (status.state === 'failed' && status.message) return `Save failed: ${status.message}`
  if ((status.state === 'unsaved' || status.state === 'offline') && status.message)
    return status.message
  return STATUS_WORDS[status.state]
}

export function TopBar({
  title,
  onTitle,
  status,
  mode,
  onMode,
  busy,
  locked = false,
  panel,
  pages = null,
  actions,
  onBack,
  onPreview,
  onPublish,
  onDownload,
  onDiscard,
  localBackup,
}: {
  title: string
  onTitle: (title: string) => void
  status: SaveStatus
  mode: EditorMode
  onMode: (mode: EditorMode) => void
  busy: boolean
  locked?: boolean
  panel: { label: string; open: boolean; onToggle: () => void } | null
  pages?: { open: boolean; count: number; onToggle: () => void } | null
  actions?: ReactNode
  onBack: () => void
  onPreview: () => void
  onPublish: () => void
  onDownload: () => void
  onDiscard: () => void
  localBackup: boolean
}) {
  const problem =
    status.state === 'failed' || status.state === 'conflict' || status.state === 'offline'
  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        flexWrap: 'wrap',
        gap: 8,
        padding: '8px 16px',
        borderBottom: '1px solid var(--ds-border)',
        background: 'var(--ds-surface)',
      }}
    >
      <IconButton label="Back" variant="invisible" size="icon-sm" onClick={onBack}>
        <ArrowLeftIcon aria-hidden size={16} />
      </IconButton>
      <div style={{ flex: '1 1 220px', minWidth: 160 }}>
        <TextInput
          aria-label="Title"
          value={title}
          placeholder="Untitled document"
          autoComplete="off"
          disabled={locked}
          onValueChange={onTitle}
        />
      </div>
      <span
        role="status"
        aria-live="polite"
        style={{
          fontSize: 13,
          color: problem ? 'var(--ds-warn-ink)' : 'var(--ds-text-muted)',
          whiteSpace: 'nowrap',
        }}
      >
        {statusWord(status)}
      </span>
      {!localBackup && (
        <span style={{ fontSize: 12, color: 'var(--ds-warn-ink)' }}>No backup on this device</span>
      )}
      <ToggleGroup
        type="single"
        size="small"
        aria-label="Document type"
        value={mode}
        disabled={locked}
        onValueChange={(next) => {
          if (next === 'document' || next === 'slides') onMode(next)
        }}
      >
        <ToggleGroup.Item value="document">Document</ToggleGroup.Item>
        <ToggleGroup.Item value="slides">Slides</ToggleGroup.Item>
      </ToggleGroup>
      {actions}
      {pages && (
        <Button
          type="button"
          variant={pages.open ? 'secondary' : 'invisible'}
          aria-pressed={pages.open}
          aria-label={
            pages.count > 0
              ? `Pages, ${pages.count} draft ${pluralWord(pages.count, 'page')}`
              : 'Pages'
          }
          onClick={pages.onToggle}
        >
          Pages{pages.count > 0 ? ` (${pages.count})` : ''}
        </Button>
      )}
      {panel && (
        <IconButton
          label={`${panel.open ? 'Hide' : 'Show'} ${panel.label}`}
          variant={panel.open ? 'secondary' : 'invisible'}
          size="icon-sm"
          aria-pressed={panel.open}
          onClick={panel.onToggle}
        >
          <MessageSquareIcon aria-hidden size={16} />
        </IconButton>
      )}
      <Button type="button" variant="secondary" disabled={busy} onClick={onPreview}>
        <EyeIcon aria-hidden size={16} /> Preview
      </Button>
      <Button type="button" variant="primary" disabled={busy} onClick={onPublish}>
        <SendIcon aria-hidden size={16} /> Publish
      </Button>
      <DropdownMenu>
        <DropdownMenu.Trigger asChild>
          <IconButton label="More" variant="invisible" size="icon-sm">
            <MoreHorizontalIcon aria-hidden size={16} />
          </IconButton>
        </DropdownMenu.Trigger>
        <DropdownMenu.Content align="end">
          <DropdownMenu.Item onSelect={onDownload}>
            <DownloadIcon aria-hidden size={14} /> Download as Markdown
          </DropdownMenu.Item>
          <DropdownMenu.Item onSelect={onDiscard}>
            <Trash2Icon aria-hidden size={14} /> Discard this working copy
          </DropdownMenu.Item>
        </DropdownMenu.Content>
      </DropdownMenu>
    </div>
  )
}
