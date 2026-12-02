import { toast } from '../../patterns/toast'
import { useQueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { StoreUploadDialog } from '../chat/StoreUploadDialog'
import type { StoreKind } from '../chat/uploadsApi'
import { BulkBar, ConfirmAction } from '../../patterns'
import { ShareDialog } from '../share-dialog/ShareDialog'
import type { Dialog } from './addMenu'
import { KEYS, type CreatedCollection, type LibraryClient } from './api'
import { MoveToFolderDialog } from './MoveToFolderDialog'
import { NewFolderDialog } from './NewFolderDialog'
import { PairDialog } from './PairDialog'
import { sourceIdOf, type Entry } from './types'
import { UploadDialog } from './UploadDialog'
import type { LibraryActions } from './useLibraryActions'

export interface LibraryDialogsProps {
  api: ApiClient
  brand: string
  onUploaded: (kind: StoreKind) => void
  client: LibraryClient
  isAdmin: boolean
  dialog: Dialog | null
  openDialog: (dialog: Dialog) => void
  close: () => void
  actions: LibraryActions
  myFolders: Entry[]
  folders: Entry[]
  pairCandidates: Entry[]
  canCreateFolder: boolean
  checked: Entry[]
  clearChecked: () => void
  onCreated: (created?: CreatedCollection) => void
}

export function LibraryDialogs({
  api,
  brand,
  onUploaded,
  client,
  isAdmin,
  dialog,
  openDialog,
  close,
  actions,
  myFolders,
  folders,
  pairCandidates,
  canCreateFolder,
  checked,
  clearChecked,
  onCreated,
}: LibraryDialogsProps) {
  const queryClient = useQueryClient()
  const shareEntry = dialog?.type === 'share' ? dialog.entry : null
  const privateEntry = dialog?.type === 'private' ? dialog.entry : null
  return (
    <>
      <UploadDialog
        open={dialog?.type === 'upload'}
        onOpenChange={(open) => !open && close()}
        client={client}
        folders={myFolders}
        initialFiles={dialog?.type === 'upload' ? dialog.files : undefined}
        initialTarget={dialog?.type === 'upload' ? dialog.target : undefined}
        onUploaded={({ collection, rejected }) => {
          close()
          if (rejected) {
            toast.warning('Some files could not be added', {
              description: 'Open the folder to see what was refused.',
            })
            window.location.assign(
              `/library/${encodeURIComponent(collection.slug || collection.id)}`,
            )
            return
          }
          toast.success('Uploaded')
          onCreated(collection)
        }}
      />
      <NewFolderDialog
        open={dialog?.type === 'folder'}
        onOpenChange={(open) => !open && close()}
        client={client}
        onCreated={(collection) => {
          close()
          toast.success(`Created the folder ${collection.name ?? ''}`.trim())
          onCreated(collection)
        }}
      />
      <PairDialog
        open={dialog?.type === 'pair'}
        onOpenChange={(open) => !open && close()}
        client={client}
        seeds={dialog?.type === 'pair' ? dialog.seeds : []}
        candidates={pairCandidates}
        onCreated={({ collection, failed: partial }) => {
          close()
          clearChecked()
          if (partial) toast.error('Created the folder, but some files could not be moved into it')
          else toast.success('Created the folder')
          onCreated(collection)
        }}
      />
      <MoveToFolderDialog
        open={dialog?.type === 'move'}
        onOpenChange={(open) => !open && close()}
        files={dialog?.type === 'move' ? dialog.files : []}
        folders={folders}
        canCreate={canCreateFolder}
        onMove={async (files, folder) => {
          for (const file of files.filter((f) => sourceIdOf(f) !== folder.id)) {
            if (!(await actions.moveFile(file.page.file_id, sourceIdOf(file), folder))) return false
          }
          clearChecked()
          return true
        }}
        onNewFolder={(files) => openDialog({ type: 'pair', seeds: files })}
      />
      {dialog?.type === 'package' && (
        <StoreUploadDialog
          api={api}
          brand={brand}
          onClose={close}
          onSaved={(kind) => {
            void queryClient.invalidateQueries({ queryKey: KEYS.all })
            onUploaded(kind)
          }}
        />
      )}
      {shareEntry && shareEntry.page.share_type && (
        <ShareDialog
          api={api}
          request={{
            resourceType: shareEntry.page.share_type,
            resourceId: shareEntry.id,
            title: shareEntry.name,
            isAdmin,
          }}
          onClose={close}
          onDeclinesSeen={() => undefined}
          onSaved={() => {
            close()
            void queryClient.invalidateQueries({ queryKey: KEYS.all })
          }}
        />
      )}
      <ConfirmAction
        open={privateEntry !== null}
        title={`Make “${privateEntry?.name ?? ''}” private?`}
        body="It will stop being visible to everyone here."
        confirmLabel="Make private"
        busy={false}
        tone="primary"
        onCancel={close}
        onConfirm={() => {
          if (!privateEntry) return
          close()
          void actions.makePrivate(privateEntry)
        }}
      />
      <BulkBar
        count={checked.length}
        label="Selected files"
        actions={[
          {
            label: 'Put in a new folder',
            disabled: checked.length < 2,
            disabledReason: 'Select 2 or more files',
            onClick: () => openDialog({ type: 'pair', seeds: checked }),
          },
          {
            label: 'Move to folder…',
            onClick: () => openDialog({ type: 'move', files: checked }),
          },
        ]}
        onClear={clearChecked}
      />
    </>
  )
}
