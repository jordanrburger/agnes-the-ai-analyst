import { Button, TextInput, ToggleGroup } from '@keboola/design'
import { EyeIcon, MessageSquareIcon, SparklesIcon } from '@keboola/design/icons'
import type { ReactNode } from 'react'
import { IconButton, KindTile, RecordBar, useNarrow, type OverflowMenuItem } from '../../patterns'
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
  return status.state === 'failed' && status.message
    ? `Save failed: ${status.message}`
    : STATUS_WORDS[status.state]
}

export interface TopBarPanel {
  kind: 'comments' | 'assistant'
  open: boolean
  count?: number
  onToggle: () => void
}

export function TopBar({
  title,
  onTitle,
  status,
  mode,
  onMode,
  busy,
  panel,
  actions,
  backLabel,
  editingVersion,
  publishedAs,
  onBack,
  onPreview,
  onPublish,
  onDownload,
  onDiscard,
  canDiscard = true,
  localBackup,
}: {
  title: string
  onTitle: (title: string) => void
  status: SaveStatus
  mode: EditorMode
  onMode: (mode: EditorMode) => void
  busy: boolean
  panel: TopBarPanel | null
  actions?: ReactNode
  backLabel: string
  editingVersion: number | null
  publishedAs: number | null
  onBack: () => void
  onPreview: () => void
  onPublish: () => void
  onDownload: () => void
  onDiscard: () => void
  canDiscard?: boolean
  localBackup: boolean
}) {
  const narrow = useNarrow('(max-width: 767px)')
  const problem =
    status.state === 'failed' || status.state === 'conflict' || status.state === 'offline'
  const other: EditorMode = mode === 'slides' ? 'document' : 'slides'
  const menu: OverflowMenuItem[] = [
    ...(narrow
      ? [
          { label: 'Preview', onSelect: onPreview, disabled: busy },
          {
            label: other === 'slides' ? 'Show as slides' : 'Show as a document',
            onSelect: () => onMode(other),
          },
        ]
      : []),
    { label: 'Download as Markdown', onSelect: onDownload, separator: narrow },
    ...(narrow && canDiscard
      ? [
          {
            label: 'Discard unpublished changes…',
            onSelect: onDiscard,
            danger: true,
            separator: true,
          },
        ]
      : []),
  ]
  return (
    <RecordBar
      back={{ label: backLabel, onClick: onBack }}
      lead={<KindTile kind="page" size={20} />}
      title={title || 'Untitled document'}
      titleField={
        <TextInput
          aria-label="Title"
          value={title}
          placeholder="Untitled document"
          autoComplete="off"
          onValueChange={onTitle}
        />
      }
      marks={
        <>
          {editingVersion !== null && (
            <span style={{ fontSize: 13, color: 'var(--ds-text-secondary)', whiteSpace: 'nowrap' }}>
              Editing v{editingVersion}
            </span>
          )}
          <span
            role="status"
            aria-live="polite"
            style={{
              fontSize: 13,
              color: problem ? 'var(--ds-warn-ink)' : 'var(--ds-text-muted)',
              whiteSpace: 'nowrap',
            }}
          >
            {publishedAs !== null && status.state === 'saved'
              ? `Published as v${publishedAs}`
              : statusWord(status)}
          </span>
          {!localBackup && (
            <span style={{ fontSize: 12, color: 'var(--ds-warn-ink)', whiteSpace: 'nowrap' }}>
              No backup on this device
            </span>
          )}
        </>
      }
      tools={
        <>
          <ToggleGroup
            type="single"
            size="small"
            aria-label="Document type"
            value={mode}
            onValueChange={(next) => {
              if (next === 'document' || next === 'slides') onMode(next)
            }}
          >
            <ToggleGroup.Item value="document">Document</ToggleGroup.Item>
            <ToggleGroup.Item value="slides">Slides</ToggleGroup.Item>
          </ToggleGroup>
          {!narrow && actions}
          <IconButton
            label="Preview"
            variant="invisible"
            size="icon-sm"
            disabled={busy}
            onClick={onPreview}
          >
            <EyeIcon aria-hidden size={16} />
          </IconButton>
        </>
      }
      primaryAction={
        <>
          {narrow && actions}
          {!narrow && canDiscard && (
            <Button
              type="button"
              size="small"
              variant="invisible"
              disabled={busy}
              onClick={onDiscard}
            >
              Discard
            </Button>
          )}
          <Button
            type="button"
            size="small"
            variant={publishedAs !== null && status.state === 'saved' ? 'secondary' : 'primary'}
            disabled={busy}
            onClick={onPublish}
          >
            Publish
          </Button>
        </>
      }
      menu={menu}
      panel={
        panel
          ? panel.kind === 'comments'
            ? {
                open: panel.open,
                onToggle: panel.onToggle,
                text: 'Comments',
                icon: <MessageSquareIcon aria-hidden size={14} />,
                count: panel.count || undefined,
              }
            : {
                open: panel.open,
                onToggle: panel.onToggle,
                text: 'Agnes',
                icon: <SparklesIcon aria-hidden size={14} />,
              }
          : undefined
      }
    />
  )
}
