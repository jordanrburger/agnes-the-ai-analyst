import { AppLink } from '../../patterns'
import { Button } from '@keboola/design'
import type { ReactNode } from 'react'
import { UPLOAD_LABEL, type Dialog } from './addMenu'
import type { LibraryPage, Surface, ViewId } from './types'

const actions = (children: ReactNode) => (
  <span className="tw:mt-2 tw:flex tw:flex-wrap tw:justify-center tw:gap-2">{children}</span>
)

export interface EmptyArgs {
  surface?: Surface
  data: LibraryPage | undefined
  isAdmin: boolean
  emptyLibrary: boolean
  openDialog: (dialog: Dialog) => void
  headerUploads: boolean
  view?: ViewId | null
}

const NOT_SHARED: Partial<Record<ViewId, string>> = {
  data: 'No data packages or ready answers have been shared with you yet.',
}

export function emptyMessage({
  surface = 'library',
  data,
  isAdmin,
  emptyLibrary,
  openDialog,
  headerUploads,
  view,
}: EmptyArgs): ReactNode {
  const upload = (variant: 'primary' | 'secondary') =>
    data?.add_menu.upload && !headerUploads ? (
      <Button type="button" variant={variant} onClick={() => openDialog({ type: 'upload' })}>
        {UPLOAD_LABEL}
      </Button>
    ) : null
  const notShared = view ? NOT_SHARED[view] : undefined
  if (notShared && !isAdmin) return `${notShared} Ask an admin to share more with you.`
  if (!emptyLibrary) return 'Nothing in this view yet.'
  if (surface === 'plugins')
    return data?.add_menu.build ? (
      <>
        No connections, skills or plugins yet. Build a skill to teach your agents how your team
        works.
        {actions(
          <Button asChild variant="primary">
            <AppLink href="/skills?type=skill">Build a skill</AppLink>
          </Button>,
        )}
      </>
    ) : (
      'No connections, skills or plugins have been shared with you yet. Ask an admin for the ones you need.'
    )
  if (data?.load_errors.length)
    return (
      <>
        Your library could not be loaded. Nothing could be read just now, so this list is empty, but
        your library may not be. Reload to try again; if it keeps happening, tell an admin.
        {actions(
          <Button type="button" variant="primary" onClick={() => window.location.reload()}>
            Reload
          </Button>,
        )}
      </>
    )
  if (data?.grantable_exists)
    return isAdmin ? (
      <>
        Nothing has been shared with you yet. This workspace does hold content, and data packages,
        memory and plugins reach people through a grant. You are that admin: grant a group on the
        access page, then check the result on the person's page in People.
        {actions(
          <>
            <Button asChild variant="primary">
              <AppLink href="/admin/access">Grant access</AppLink>
            </Button>
            <Button asChild variant="secondary">
              <AppLink href="/admin/users">Check a person's access</AppLink>
            </Button>
          </>,
        )}
      </>
    ) : (
      <>
        Nothing has been shared with you yet. This workspace does hold content, but it reaches you
        through a grant. Ask an admin to grant your group what you need.
        {actions(upload('secondary'))}
      </>
    )
  return (
    <>
      Your library is empty. Upload files to get started. Everything you add lands here, ready to
      share.
      {actions(upload('primary'))}
    </>
  )
}
