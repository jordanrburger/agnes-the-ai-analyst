import { Badge, Button, TextInput } from '@keboola/design'
import { File, RefreshCwIcon } from '@keboola/design/icons'
import { useEffect, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { StateView } from '../../patterns'
import { GroupHeading } from '../../patterns/GroupHeading'
import { IconButton } from '../../patterns/IconButton'
import { SidePanel } from '../../patterns/SidePanel'
import { matchesAllTerms, QUICK_FILTER_THRESHOLD } from '../../patterns/quickFilter'
import type { ChatApi, SessionFile } from './api'
import { rowTitle } from './artifactStrip'
import { ConversationArtifactRow } from './ConversationArtifactRow'
import type { ConversationArtifact } from './model'
import { PublishFileDialog } from './PublishFileDialog'
import { ConversationFileRow } from './ConversationFileRow'
import { deliverablesFirst, fileErrorMessage, type FileRef } from './sessionFiles'
import type { LibrarySaves } from './useLibrarySaves'
import type { SessionFilesState } from './useSessionFiles'

const NOTHING =
  'Nothing here yet. Artifacts the agent opens or changes, and files you upload or it makes, show up here.'

export const FILES_PANEL_BUTTON_ID = 'chat-files-panel-open'
const FILES_PANEL_ID = 'chat-files-panel'

export interface ArtifactDockAccess {
  can: (item: ConversationArtifact) => boolean
  show: (item: ConversationArtifact) => void
}

export const ConversationContents = ({
  api,
  client,
  chatId,
  artifacts,
  dock,
  files,
  saves,
  publicLinks,
  onPreview,
}: {
  api: ApiClient
  client: ChatApi
  chatId: string
  artifacts: readonly ConversationArtifact[]
  dock: ArtifactDockAccess | null
  files: SessionFilesState
  saves: LibrarySaves
  publicLinks: boolean
  onPreview: (file: FileRef) => void
}) => {
  const [query, setQuery] = useState('')
  const [publishing, setPublishing] = useState<SessionFile | null>(null)
  const listing = files.data
  const noFiles =
    !files.isPending &&
    !files.isError &&
    (listing?.supported === false || listing?.files.length === 0)
  const filterable = artifacts.length + (listing?.files.length ?? 0) > QUICK_FILTER_THRESHOLD
  const term = filterable ? query : ''
  const shownArtifacts = artifacts.filter((item) => matchesAllTerms(rowTitle(item), term))
  const shownFiles = deliverablesFirst(listing?.files ?? []).filter((file) =>
    matchesAllTerms([file.name, file.path], term),
  )
  const filtering = term.trim() !== ''
  const filesComplete =
    !files.isPending && !files.isError && listing?.supported === true && !listing.truncated
  const hideFiles = noFiles || (filtering && filesComplete && shownFiles.length === 0)
  const nothingMatches = filtering && shownArtifacts.length === 0 && hideFiles
  return (
    <>
      <div className="conversation-files">
        {artifacts.length === 0 && noFiles ? (
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{NOTHING}</p>
        ) : (
          <>
            {filterable && (
              <TextInput
                aria-label="Filter artifacts and files"
                placeholder="Filter artifacts and files"
                autoComplete="off"
                value={query}
                onValueChange={setQuery}
              />
            )}
            {nothingMatches && (
              <p className="tw:m-0 tw:pt-3 tw:text-sm tw:text-muted-foreground">
                Nothing matches “{query.trim()}”.
              </p>
            )}
            {shownArtifacts.length > 0 && (
              <section aria-labelledby="chat-contents-artifacts">
                <GroupHeading
                  id="chat-contents-artifacts"
                  level="h3"
                  label="Artifacts"
                  count={shownArtifacts.length}
                />
                {shownArtifacts.map((item) => (
                  <ConversationArtifactRow
                    key={`${item.artifact_id}-${item.share_id ?? ''}`}
                    item={item}
                    onPick={() => {}}
                    onShowBeside={dock?.can(item) ? () => dock.show(item) : null}
                  />
                ))}
              </section>
            )}
            {!hideFiles && (
              <section aria-labelledby="chat-contents-files">
                <GroupHeading
                  id="chat-contents-files"
                  level="h3"
                  label="Files"
                  count={listing ? shownFiles.length : undefined}
                />
                {files.isPending ? (
                  <StateView state="loading" message="Loading files…" />
                ) : files.isError || !listing ? (
                  <StateView
                    state="failed"
                    message={`Couldn't load files. ${fileErrorMessage(files.error, '')}`.trim()}
                    action={
                      <Button variant="secondary" size="small" onClick={files.refresh}>
                        Retry
                      </Button>
                    }
                  />
                ) : (
                  <>
                    {listing.truncated && (
                      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
                        {term.trim()
                          ? 'Searching the most recent files only.'
                          : 'Showing the most recent files only.'}
                      </p>
                    )}
                    {saves.error && (
                      <p role="alert" className="tw:m-0 tw:text-sm tw:text-destructive">
                        {saves.error}
                      </p>
                    )}
                    {filtering && shownFiles.length === 0 && (
                      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
                        No recent files match “{query.trim()}”.
                      </p>
                    )}
                    {shownFiles.map((file) => (
                      <ConversationFileRow
                        key={file.path}
                        chatId={chatId}
                        file={file}
                        saved={saves.stateOf(file)}
                        onPreview={() => onPreview(file)}
                        onSave={() => saves.save(file, 'drawer')}
                        onPublish={() => setPublishing(file)}
                      />
                    ))}
                  </>
                )}
              </section>
            )}
          </>
        )}
      </div>
      {publishing && (
        <PublishFileDialog
          api={api}
          client={client}
          chatId={chatId}
          file={publishing}
          publicLinks={publicLinks}
          onClose={() => setPublishing(null)}
        />
      )}
    </>
  )
}

const overlayOpen = () =>
  Array.from(
    document.querySelectorAll('[role="dialog"], [role="alertdialog"], [role="menu"]'),
  ).some((node) => node.getClientRects().length > 0)

export const FilesPanelButton = ({
  count,
  open,
  onClick,
}: {
  count: number
  open: boolean
  onClick: () => void
}) => (
  <Button
    id={FILES_PANEL_BUTTON_ID}
    variant="invisible"
    size="small"
    aria-label={count > 0 ? `Artifacts and files, ${count}` : 'Artifacts and files'}
    aria-expanded={open}
    aria-controls={open ? FILES_PANEL_ID : undefined}
    title="Artifacts and files from this conversation"
    onClick={onClick}
  >
    <File aria-hidden />
    <span className="chat-thread-header__label">Files</span>
    {count > 0 && <Badge color="gray-inverse">{count}</Badge>}
  </Button>
)

export const ConversationFilesPanel = ({
  open,
  onOpenChange,
  ...contents
}: Parameters<typeof ConversationContents>[0] & {
  open: boolean
  onOpenChange: (open: boolean) => void
}) => {
  const close = (next: boolean) => {
    onOpenChange(next)
    if (!next) document.getElementById(FILES_PANEL_BUTTON_ID)?.focus()
  }
  useEffect(() => {
    if (!open) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented || overlayOpen()) return
      onOpenChange(false)
      document.getElementById(FILES_PANEL_BUTTON_ID)?.focus()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [open, onOpenChange])
  return (
    <SidePanel
      docked
      open={open}
      onOpenChange={close}
      title="Files"
      closeLabel="Close files"
      bar={{
        icons: (
          <IconButton
            variant="invisible"
            size="icon"
            label="Refresh files"
            onClick={contents.files.refresh}
          >
            <RefreshCwIcon aria-hidden size={16} />
          </IconButton>
        ),
      }}
    >
      <div id={FILES_PANEL_ID}>
        <ConversationContents {...contents} />
      </div>
    </SidePanel>
  )
}
