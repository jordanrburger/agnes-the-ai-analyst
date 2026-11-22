import { FileDiff, Minimize2 } from '@keboola/design/icons'
import { useNavigate } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useCallback, useMemo, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { AppLink, IconButton, StatusMark, type ViewerPageProps } from '../../patterns'
import { LeaveGuard } from '../../patterns/leaveGuard'
import { dataAppDetailApi } from '../data-app-detail/api'
import { DETAIL_QUERY_KEY } from '../data-app-detail/keys'
import type { DataAppDetail } from '../data-app-detail/types'
import { ChangesView } from './ChangesView'
import { CodeCanvas } from './CodeView'
import { CodeTree } from './CodeTree'
import { ConflictPanel } from './ConflictPanel'
import { DraftSwitcher } from './DraftSwitcher'
import { PublishControl } from './PublishDialog'
import { CloneButton } from './TreeMenus'
import { useCodeSession } from './useCodeSession'
import { FileNotes, WorkspaceNotes, hasFileNotes, hasWorkspaceNotes } from './WorkspaceNotes'

export type CodePage = Omit<ViewerPageProps<DataAppDetail>, 'loading' | 'notFound' | 'failed'>

function appHref(slug: string, path: string): string {
  const base = `/apps/detail/${encodeURIComponent(slug)}`
  return path ? `${base}?file=${encodeURIComponent(path)}#code` : base
}

export function useCodePage({
  api,
  slug,
  initialPath,
}: {
  api: ApiClient
  slug: string
  initialPath: string
}): { page: CodePage; overlays: ReactNode } {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const query = useQuery({ queryKey: DETAIL_QUERY_KEY(slug), queryFn: () => client.get(slug) })
  const navigate = useNavigate()
  const onDraftCreated = useCallback(
    (draftSlug: string, path: string) => {
      void navigate({
        to: '/apps/detail/$slug/code',
        params: { slug: draftSlug },
        search: path ? { file: path } : {},
      })
    },
    [navigate],
  )
  const session = useCodeSession({
    api,
    app: query.data,
    slug,
    active: Boolean(query.data),
    othersReadOnly: true,
    initialPath,
    onDraftCreated,
  })
  const [panel, setPanel] = useState<string | null>(null)
  const [leadingOpen, setLeadingOpen] = useState(true)
  const changed = session.changes.data?.files.length ?? 0
  const askAgnes = {
    kind: 'link' as const,
    href: `/chat?data_app=${encodeURIComponent(session.slug)}`,
  }
  const page: CodePage = {
    query,
    panel,
    onPanelChange: setPanel,
    leadingOpen,
    onLeadingChange: setLeadingOpen,
    bar: (app) => ({
      back: { href: appHref(app.slug, session.openPath), label: 'Back to the app' },
      crumbs: [{ label: app.name, href: appHref(app.slug, '') }],
      title: 'Code',
      marks: session.isDraft && changed > 0 ? <StatusMark tone="unpublished" /> : undefined,
      secondaryAction:
        session.viewing.kind === 'mine' ? <CloneButton session={session} /> : undefined,
      tools: (
        <IconButton label="Exit full screen" variant="invisible" size="icon-sm" asChild>
          <AppLink href={appHref(app.slug, session.openPath)}>
            <Minimize2 aria-hidden size={16} />
          </AppLink>
        </IconButton>
      ),
      primaryAction: (
        <PublishControl
          session={session}
          onPublished={(result) => {
            if (result.draft_removed)
              void navigate({ to: '/apps/detail/$slug', params: { slug: session.liveSlug } })
          }}
        />
      ),
      panelEntry: {
        tab: 'changes',
        text: 'Changes',
        icon: <FileDiff aria-hidden size={16} />,
      },
    }),
    leading: () => ({
      label: 'Files',
      body: (
        <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-3">
          <DraftSwitcher session={session} />
          <CodeTree session={session} heading={false} />
        </div>
      ),
    }),
    banners: () =>
      hasWorkspaceNotes(session) || hasFileNotes(session) ? (
        <>
          <WorkspaceNotes session={session} />
          <FileNotes session={session} />
        </>
      ) : null,
    canvas: () =>
      session.pendingConflicts ? (
        <ConflictPanel session={session} ask={askAgnes} />
      ) : (
        <CodeCanvas session={session} />
      ),
    panels: () => [
      {
        value: 'changes',
        label: 'Changes',
        count: changed,
        body: (
          <ChangesView session={session} isDraft={session.isDraft} onOpenFile={() => undefined} />
        ),
      },
    ],
  }
  const overlays = (
    <LeaveGuard
      dirty={session.dirty}
      copy={{
        title: 'Discard unsaved edits?',
        body: 'Edits you have not saved will be lost.',
        confirmLabel: 'Discard',
      }}
    />
  )
  return { page, overlays }
}
