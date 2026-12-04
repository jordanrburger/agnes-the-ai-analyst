import { Button, TextInput } from '@keboola/design'
import { useEffect, useState, type ReactNode } from 'react'
import {
  FileTextIcon,
  LayersIcon,
  MessageSquareIcon,
  Redo2Icon,
  Undo2Icon,
} from '@keboola/design/icons'
import {
  AgnesSparkle,
  IconButton,
  KindTile,
  RecordBar,
  useNarrow,
  type OverflowMenuItem,
} from '../../patterns'
import { pluralWord } from '../../patterns/pluralize'
import { useBrand } from '../../brand'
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

export interface TopBarHistory {
  canUndo: boolean
  canRedo: boolean
  lockedReason?: string
  onUndo: () => void
  onRedo: () => void
}

export interface TopBarPanel {
  kind: 'comments' | 'assistant' | 'pages' | 'space'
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
  locked = false,
  panels,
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
  history,
  pageSettings,
  onPageSettings,
  onShare,
  onSettings,
  share,
  renameSignal = 0,
  leading,
  crumbs,
}: {
  title: string
  onTitle: (title: string) => void
  status: SaveStatus
  mode: EditorMode
  onMode: (mode: EditorMode) => void
  busy: boolean
  locked?: boolean
  panels: TopBarPanel[]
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
  history?: TopBarHistory
  pageSettings?: ReactNode
  onPageSettings?: () => void
  onShare?: () => void
  onSettings?: () => void
  share?: ReactNode
  renameSignal?: number
  leading?: { open: boolean; onToggle: () => void; label: string }
  crumbs?: { label: string; href: string }[]
}) {
  const brand = useBrand()
  const narrow = useNarrow('(max-width: 767px)')
  const [renaming, setRenaming] = useState(() => !title.trim())
  useEffect(() => {
    if (renameSignal > 0) setRenaming(true)
  }, [renameSignal])
  const problem =
    status.state === 'failed' || status.state === 'conflict' || status.state === 'offline'
  const other: EditorMode = mode === 'slides' ? 'document' : 'slides'
  const undoReason = history?.lockedReason ?? (history?.canUndo ? undefined : 'Nothing to undo.')
  const redoReason = history?.lockedReason ?? (history?.canRedo ? undefined : 'Nothing to redo.')
  const menu: OverflowMenuItem[] = [
    ...(narrow && history
      ? [
          {
            label: 'Undo',
            onSelect: history.onUndo,
            disabled: !!undoReason,
            disabledReason: undoReason,
          },
          {
            label: 'Redo',
            onSelect: history.onRedo,
            disabled: !!redoReason,
            disabledReason: redoReason,
          },
        ]
      : []),
    {
      label: 'Rename',
      onSelect: () => setRenaming(true),
      disabled: locked,
      disabledReason: locked ? 'This page is read-only.' : undefined,
      separator: narrow && !!history,
    },
    ...(onShare ? [{ label: 'Share…', onSelect: onShare }] : []),
    ...(onSettings ? [{ label: 'Settings…', onSelect: onSettings }] : []),
    {
      label: 'Preview',
      onSelect: onPreview,
      disabled: busy,
      separator: Boolean(onShare || onSettings),
    },
    {
      label: other === 'slides' ? 'Show as slides' : 'Show as a document',
      onSelect: () => onMode(other),
      disabled: locked,
      disabledReason: locked ? 'This page is read-only.' : undefined,
    },
    ...(narrow && onPageSettings ? [{ label: 'Page style…', onSelect: onPageSettings }] : []),
    { label: 'Download as Markdown', onSelect: onDownload, separator: true },
    ...(canDiscard
      ? [
          {
            label: 'Discard unpublished changes…',
            onSelect: onDiscard,
            disabled: busy,
            danger: true,
            separator: true,
          },
        ]
      : []),
  ]
  return (
    <RecordBar
      back={{ label: backLabel, onClick: onBack }}
      leading={leading}
      crumbs={crumbs && crumbs.length > 0 ? crumbs : undefined}
      lead={<KindTile kind="page" size={20} />}
      title={title || 'Untitled document'}
      titleMenu
      menuLabel="Document actions"
      titleField={
        renaming ? (
          <TextInput
            aria-label="Title"
            value={title}
            placeholder="Untitled document"
            autoComplete="off"
            autoFocus
            onValueChange={onTitle}
            onBlur={() => {
              if (title.trim()) setRenaming(false)
            }}
            onKeyDown={(event) => {
              if ((event.key === 'Enter' || event.key === 'Escape') && title.trim()) {
                event.preventDefault()
                setRenaming(false)
              }
            }}
          />
        ) : undefined
      }
      marks={
        <>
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
              : editingVersion !== null
                ? `Editing v${editingVersion} · ${statusWord(status)}`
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
        history || pageSettings || share ? (
          <>
            {history && (
              <>
                <IconButton
                  label="Undo"
                  variant="invisible"
                  size="icon-sm"
                  disabledReason={undoReason}
                  onMouseDown={(event) => event.preventDefault()}
                  onClick={history.onUndo}
                >
                  <Undo2Icon aria-hidden size={16} />
                </IconButton>
                <IconButton
                  label="Redo"
                  variant="invisible"
                  size="icon-sm"
                  disabledReason={redoReason}
                  onMouseDown={(event) => event.preventDefault()}
                  onClick={history.onRedo}
                >
                  <Redo2Icon aria-hidden size={16} />
                </IconButton>
              </>
            )}
            {pageSettings}
            {share}
          </>
        ) : undefined
      }
      primaryAction={
        <Button
          type="button"
          size="small"
          variant={publishedAs !== null && status.state === 'saved' ? 'secondary' : 'primary'}
          disabled={busy}
          onClick={onPublish}
        >
          Publish
        </Button>
      }
      menu={menu}
      panel={panels.map((panel) =>
        panel.kind === 'comments'
          ? {
              open: panel.open,
              onToggle: panel.onToggle,
              text: 'Comments',
              icon: <MessageSquareIcon aria-hidden size={16} />,
              count: panel.count || undefined,
              iconOnly: true,
            }
          : panel.kind === 'pages'
            ? {
                open: panel.open,
                onToggle: panel.onToggle,
                text: panel.count
                  ? `Pages, ${panel.count} draft ${pluralWord(panel.count, 'page')}`
                  : 'Pages',
                icon: <FileTextIcon aria-hidden size={16} />,
                iconOnly: true,
              }
            : panel.kind === 'space'
              ? {
                  open: panel.open,
                  onToggle: panel.onToggle,
                  text: 'Space',
                  icon: <LayersIcon aria-hidden size={16} />,
                  iconOnly: true,
                }
              : {
                  open: panel.open,
                  onToggle: panel.onToggle,
                  text: brand.full,
                  icon: <AgnesSparkle size={14} />,
                  ai: true,
                },
      )}
    />
  )
}
