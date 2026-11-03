import { Badge, Button, Popover } from '@keboola/design'
import { Layers } from '@keboola/design/icons'
import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import { StateView } from '../../patterns'
import { GroupHeading } from '../../patterns/GroupHeading'
import type { ChatApi, SessionFile } from './api'
import { ConversationArtifactRow } from './ConversationArtifactRow'
import type { ConversationArtifact } from './model'
import { PublishFileDialog } from './PublishFileDialog'
import { SessionFileRow } from './SessionFileRow'
import { deliverablesFirst, fileErrorMessage, type FileRef } from './sessionFiles'
import type { LibrarySaves } from './useLibrarySaves'
import type { SessionFilesState } from './useSessionFiles'

const NOTHING =
  'Nothing here yet. Artifacts the assistant opens or changes, and files it makes, show up here.'

export const FILES_BUTTON_ID = 'chat-session-files'

export interface ArtifactDockAccess {
  can: (item: ConversationArtifact) => boolean
  show: (item: ConversationArtifact) => void
}

export const ConversationPopover = ({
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
  const [open, setOpen] = useState(false)
  const [publishing, setPublishing] = useState<SessionFile | null>(null)
  const count = files.count + artifacts.length
  const listing = files.data
  const noFiles =
    !files.isPending &&
    !files.isError &&
    (listing?.supported === false || listing?.files.length === 0)
  const pick = (then: () => void) => () => {
    setOpen(false)
    then()
  }
  return (
    <>
      <Popover open={open} onOpenChange={setOpen}>
        <Popover.Trigger asChild>
          <Button
            id={FILES_BUTTON_ID}
            variant="invisible"
            size="small"
            aria-label={count > 0 ? `Artifacts and files, ${count}` : 'Artifacts and files'}
            title="Artifacts and files from this conversation"
          >
            <Layers aria-hidden />
            <span className="chat-thread-header__label">Artifacts and files</span>
            {count > 0 && <Badge color="gray-inverse">{count}</Badge>}
          </Button>
        </Popover.Trigger>
        <Popover.Content
          align="end"
          aria-label="Artifacts and files"
          className="conversation-contents"
          tabIndex={-1}
          onOpenAutoFocus={(event) => {
            event.preventDefault()
            if (event.currentTarget instanceof HTMLElement)
              event.currentTarget.focus({ preventScroll: true })
          }}
        >
          {artifacts.length === 0 && noFiles ? (
            <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{NOTHING}</p>
          ) : (
            <>
              {artifacts.length > 0 && (
                <section aria-labelledby="chat-contents-artifacts">
                  <GroupHeading
                    id="chat-contents-artifacts"
                    level="h3"
                    label="Artifacts"
                    count={artifacts.length}
                  />
                  {artifacts.map((item) => (
                    <ConversationArtifactRow
                      key={`${item.artifact_id}-${item.share_id ?? ''}`}
                      item={item}
                      onPick={() => setOpen(false)}
                      onShowBeside={dock?.can(item) ? pick(() => dock.show(item)) : null}
                    />
                  ))}
                </section>
              )}
              {!noFiles && (
                <section aria-labelledby="chat-contents-files">
                  <GroupHeading
                    id="chat-contents-files"
                    level="h3"
                    label="Files"
                    count={listing?.files.length}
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
                          Showing the most recent files only.
                        </p>
                      )}
                      {saves.error && (
                        <p role="alert" className="tw:m-0 tw:text-sm tw:text-destructive">
                          {saves.error}
                        </p>
                      )}
                      {deliverablesFirst(listing.files).map((file) => (
                        <SessionFileRow
                          key={file.path}
                          chatId={chatId}
                          file={file}
                          saved={saves.stateOf(file)}
                          onPreview={pick(() => onPreview(file))}
                          onSave={() => saves.save(file, 'drawer')}
                          onPublish={pick(() => setPublishing(file))}
                        />
                      ))}
                    </>
                  )}
                </section>
              )}
            </>
          )}
        </Popover.Content>
      </Popover>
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
