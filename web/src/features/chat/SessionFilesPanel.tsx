import { RefreshCwIcon } from '@keboola/design/icons'
import { useEffect, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { StateView } from '../../patterns'
import { IconButton } from '../../patterns/IconButton'
import { SidePanel } from '../../patterns/SidePanel'
import { useConversationActive } from '../agent-conversation/host'
import type { ChatApi, SessionFile } from './api'
import { PublishFileDialog } from './PublishFileDialog'
import { SessionFileRow } from './SessionFileRow'
import { deliverablesFirst, fileErrorMessage, type FileRef } from './sessionFiles'
import type { LibrarySaves } from './useLibrarySaves'
import type { SessionFilesState } from './useSessionFiles'
import { AppLink } from '../../patterns/AppLink'
import { TEXT_LINK } from '../../patterns/textLink'

const UNSUPPORTED =
  "Files for this conversation live in the engine's sandbox, and the engine connected to this instance doesn't expose them yet. Ask the assistant to include the content in its reply, or ask your operator about an engine upgrade."
const EMPTY =
  'No files here yet — when the assistant generates a document in this conversation, it shows up in this list.'

export const FILES_BUTTON_ID = 'chat-session-files'

const overlayOpen = () =>
  Array.from(
    document.querySelectorAll('[role="dialog"], [role="alertdialog"], [role="menu"]'),
  ).some((node) => node.getClientRects().length > 0)

export const SessionFilesPanel = ({
  api,
  client,
  chatId,
  files,
  saves,
  publicLinks,
  open,
  onOpenChange,
  onPreview,
}: {
  api: ApiClient
  client: ChatApi
  chatId: string
  files: SessionFilesState
  saves: LibrarySaves
  publicLinks: boolean
  open: boolean
  onOpenChange: (open: boolean) => void
  onPreview: (file: FileRef) => void
}) => {
  const [publishing, setPublishing] = useState<SessionFile | null>(null)
  const active = useConversationActive()

  useEffect(() => {
    if (!open || !active) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented || overlayOpen()) return
      onOpenChange(false)
      document.getElementById(FILES_BUTTON_ID)?.focus()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [open, onOpenChange, active])

  const listing = files.data
  return (
    <>
      <SidePanel
        docked
        open={open}
        onOpenChange={onOpenChange}
        title="Session files"
        closeLabel="Close session files"
        subtitle={
          <>
            Files this conversation produced — deliverables first. Open one to preview it, download
            a copy, or save it to your{' '}
            <AppLink href="/library" className={TEXT_LINK}>
              Library
            </AppLink>{' '}
            so it outlives the session.
          </>
        }
        bar={{
          icons: (
            <IconButton
              variant="invisible"
              size="icon"
              label="Refresh session files"
              onClick={files.refresh}
            >
              <RefreshCwIcon aria-hidden size={16} />
            </IconButton>
          ),
        }}
      >
        {files.isPending ? (
          <StateView state="loading" message="Loading session files…" />
        ) : files.isError || !listing ? (
          <StateView
            state="failed"
            message={`Could not load session files: ${fileErrorMessage(files.error, 'try again')}`}
          />
        ) : !listing.supported ? (
          <StateView state="blocked" message={UNSUPPORTED} />
        ) : listing.files.length === 0 ? (
          <StateView state="empty" message={EMPTY} />
        ) : (
          <div className="tw:flex tw:flex-col tw:gap-1">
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
                onPreview={() => onPreview(file)}
                onSave={() => saves.save(file, 'drawer')}
                onPublish={() => setPublishing(file)}
              />
            ))}
          </div>
        )}
      </SidePanel>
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
