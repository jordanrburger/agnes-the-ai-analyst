import { Button } from '@keboola/design'
import { ChevronDown, Code } from '@keboola/design/icons'
import { useNavigate } from '@tanstack/react-router'
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { readBootstrap } from '../../bootstrap'
import { AppLink, IconButton, Note, Segmented, StateView, pluralize } from '../../patterns'
import { LeaveGuard } from '../../patterns/leaveGuard'
import { useAppDetailPlace } from '../data-app-detail/paths'
import { stringifySearch } from '../../searchParams'
import type { DataAppDetail } from '../data-app-detail/types'
import { CodeWorkspace } from './CodeWorkspace'
import { FullScreenLink, viewParam } from './FullScreenLink'
import { isMyDraftBranch } from './draftBranch'
import { PublishControl } from './PublishDialog'
import { useCodeSession, type CodeSession } from './useCodeSession'

function safeRepoLink(url: string | null | undefined): string | null {
  if (!url) return null
  try {
    const parsed = new URL(url)
    if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') return null
    parsed.username = ''
    parsed.password = ''
    return parsed.toString()
  } catch {
    return null
  }
}

export function ExternalCode({ app }: { app: DataAppDetail }) {
  const href = safeRepoLink(app.repo_url)
  return (
    <Note tone="neutral">
      This app&apos;s code lives in{' '}
      {href ? (
        <AppLink href={href} external>
          {href}
        </AppLink>
      ) : (
        'its own git repository'
      )}
    </Note>
  )
}

function CodeSummary({ session, onOpen }: { session: CodeSession; onOpen: () => void }) {
  const files = session.tree.data?.entries.filter((entry) => entry.status !== 'D').length
  const changed = session.isDraft ? (session.changes.data?.files.length ?? 0) : 0
  const facts = session.tree.isError
    ? ["Couldn't list the files. Open the code to try again."]
    : [
        files === undefined ? null : pluralize(files, 'file'),
        changed > 0 ? `${pluralize(changed, 'file')} changed in the draft` : null,
      ].filter(Boolean)
  return (
    <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-3">
      <Button variant="secondary" size="small" onClick={onOpen}>
        <Code aria-hidden size={16} />
        Open the code
      </Button>
      {facts.length > 0 ? (
        <span className="tw:text-sm tw:text-muted-foreground">{facts.join(' · ')}</span>
      ) : null}
    </div>
  )
}

function NoCodeYet({ pushAccess }: { pushAccess?: ReactNode }) {
  return (
    <>
      <StateView
        state="empty"
        message={
          pushAccess
            ? 'No code yet. Push the first version of the app from your computer.'
            : "No code yet. The app's owner pushes the first version from their computer."
        }
      />
      {pushAccess}
    </>
  )
}

function HideCode({ onHide }: { onHide: () => void }) {
  return (
    <IconButton label="Hide code" variant="invisible" size="icon-sm" onClick={onHide}>
      <ChevronDown aria-hidden size={16} />
    </IconButton>
  )
}

function myEmail(): string {
  try {
    return readBootstrap().user.email ?? ''
  } catch {
    return ''
  }
}

function InternalCode({
  api,
  app,
  active,
  initialPath,
  initialView,
  pushAccess,
}: {
  api: ApiClient
  app: DataAppDetail
  active: boolean
  initialPath: string
  initialView?: string
  pushAccess?: ReactNode
}) {
  const navigate = useNavigate()
  const place = useAppDetailPlace()
  const onDraftCreated = useCallback(
    (draftSlug: string, path: string) => {
      void navigate({
        to: place.route,
        params: { slug: draftSlug },
        search: path ? { file: path } : {},
      })
    },
    [navigate, place.route],
  )
  const session = useCodeSession({
    api,
    app,
    slug: app.slug,
    active,
    othersReadOnly: true,
    initialPath,
    initialView,
    onDraftCreated,
  })
  const email = myEmail()
  const myDraft = !app.is_draft
    ? app.drafts?.find((draft) => isMyDraftBranch(draft.branch, email))
    : undefined
  const [view, setView] = useState<'code' | 'changes'>('code')
  const [editorOpen, setEditorOpen] = useState(Boolean(initialPath))
  const root = useRef<HTMLDivElement | null>(null)
  useEffect(() => {
    if (!initialPath || window.location.hash !== '#code') return
    const section = root.current?.closest<HTMLElement>('div[id="code"]') ?? root.current
    section?.scrollIntoView({ block: 'start' })
  }, [initialPath])
  const publish = (
    <PublishControl
      session={session}
      onPublished={(result) => {
        if (result.draft_removed)
          void navigate({ to: place.route, params: { slug: session.liveSlug } })
      }}
    />
  )
  return (
    <div ref={root} className="tw:flex tw:min-w-0 tw:flex-col tw:gap-4">
      <LeaveGuard
        dirty={session.dirty}
        copy={{
          title: 'Discard unsaved edits?',
          body: 'Edits you have not saved will be lost.',
          confirmLabel: 'Discard',
        }}
      />
      {session.noCode ? (
        <NoCodeYet pushAccess={pushAccess} />
      ) : !editorOpen ? (
        <CodeSummary session={session} onOpen={() => setEditorOpen(true)} />
      ) : (
        <CodeWorkspace
          session={session}
          view={view}
          isDraft={Boolean(app.is_draft) || session.slug !== app.slug}
          onOpenFile={() => setView('code')}
          askAgnes={{ kind: 'link', href: `/chat?data_app=${encodeURIComponent(session.slug)}` }}
          framed
          notes={
            myDraft ? (
              <Note
                tone="neutral"
                action={{
                  label: 'Open your draft',
                  href: `${place.page(myDraft.slug)}${stringifySearch({ file: session.openPath })}`,
                }}
              >
                You have a draft of this app: {myDraft.slug}
              </Note>
            ) : null
          }
          switcher={
            <>
              <Segmented
                type="single"
                size="small"
                aria-label="Code or changes"
                value={view}
                onValueChange={(value) => {
                  if (value === 'code' || value === 'changes') setView(value)
                }}
              >
                <Segmented.Item value="code">Code</Segmented.Item>
                <Segmented.Item value="changes">Changes</Segmented.Item>
              </Segmented>
              <HideCode onHide={() => setEditorOpen(false)} />
            </>
          }
          actions={
            <>
              <FullScreenLink
                slug={session.slug}
                path={session.openPath}
                view={viewParam(session.viewing)}
              />
              {publish}
            </>
          }
        />
      )}
    </div>
  )
}

export function CodeSection({
  api,
  app,
  below,
  active = true,
  initialPath = '',
  initialView,
}: {
  api: ApiClient
  app: DataAppDetail
  below?: ReactNode
  active?: boolean
  initialPath?: string
  initialView?: string
}) {
  return (
    <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-6">
      {app.repo_mode === 'external' ? (
        <>
          <ExternalCode app={app} />
          {below}
        </>
      ) : (
        <InternalCode
          key={app.slug}
          api={api}
          app={app}
          active={active}
          initialPath={initialPath}
          initialView={initialView}
          pushAccess={below}
        />
      )}
    </div>
  )
}
