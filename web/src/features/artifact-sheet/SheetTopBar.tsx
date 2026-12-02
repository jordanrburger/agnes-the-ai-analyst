import { Button, Truncated } from '@keboola/design'
import { DropdownMenu } from '../../patterns/DropdownMenu'
import {
  ArrowLeftIcon,
  DownloadIcon,
  HistoryIcon,
  MoreHorizontalIcon,
  SendIcon,
  UploadIcon,
} from '@keboola/design/icons'
import { IconButton } from '../../patterns'
import { AppLink } from '../../patterns/AppLink'
import { editorsLine, type SheetEditors } from './sheetArtifact'
import type { SaveState } from './sheetSync'

const STATUS_WORDS: Record<SaveState, string> = {
  loading: 'Opening…',
  saved: 'Saved',
  saving: 'Saving…',
  conflict: 'Changed elsewhere',
  offline: 'Offline',
  blocked: 'Save failed',
  failed: 'Save failed',
}

export function saveStatusWord(state: SaveState, readOnly: boolean): string {
  if (readOnly && (state === 'saved' || state === 'loading')) return 'Read-only'
  return STATUS_WORDS[state]
}

export function SheetTopBar({
  title,
  state,
  readOnly,
  editors,
  accessHref,
  onBack,
  onImport,
  onDownload,
  onReset,
  onPublish,
}: {
  title: string
  state: SaveState
  readOnly: boolean
  editors: SheetEditors | null
  accessHref: string
  onBack: () => void
  onImport: (() => void) | null
  onDownload: () => void
  onReset: (() => void) | null
  onPublish: (() => void) | null
}) {
  const problem = state === 'conflict' || state === 'offline' || state === 'failed'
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
      <IconButton label="Back to the artifact" variant="invisible" size="icon-sm" onClick={onBack}>
        <ArrowLeftIcon aria-hidden size={16} />
      </IconButton>
      <h1
        style={{
          flex: '1 1 200px',
          minWidth: 120,
          margin: 0,
          fontSize: 16,
          fontWeight: 600,
        }}
      >
        <Truncated text={title || 'Untitled sheet'} />
      </h1>
      <span
        role="status"
        aria-live="polite"
        style={{
          fontSize: 13,
          color: problem ? 'var(--ds-warn-ink)' : 'var(--ds-text-muted)',
          whiteSpace: 'nowrap',
        }}
      >
        {saveStatusWord(state, readOnly)}
      </span>
      {editors && (
        <span style={{ fontSize: 13, color: 'var(--ds-text-muted)' }}>
          Can edit: {editorsLine(editors)} · <AppLink href={accessHref}>Manage access</AppLink>
        </span>
      )}
      {onImport && (
        <Button type="button" variant="secondary" onClick={onImport}>
          <UploadIcon aria-hidden size={16} /> Import xlsx
        </Button>
      )}
      {onPublish && (
        <Button type="button" variant="primary" onClick={onPublish}>
          <SendIcon aria-hidden size={16} /> Publish
        </Button>
      )}
      <DropdownMenu>
        <DropdownMenu.Trigger asChild>
          <IconButton label="More" variant="invisible" size="icon-sm">
            <MoreHorizontalIcon aria-hidden size={16} />
          </IconButton>
        </DropdownMenu.Trigger>
        <DropdownMenu.Content align="end">
          <DropdownMenu.Item onSelect={onDownload}>
            <DownloadIcon aria-hidden size={14} /> Download draft as xlsx
          </DropdownMenu.Item>
          {onReset && (
            <DropdownMenu.Item onSelect={onReset}>
              <HistoryIcon aria-hidden size={14} /> Reset to a version
            </DropdownMenu.Item>
          )}
        </DropdownMenu.Content>
      </DropdownMenu>
    </div>
  )
}
