import { Button } from '@keboola/design'
import { ChevronUp, Code } from '@keboola/design/icons'
import { useNavigate } from '@tanstack/react-router'
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { readBootstrap } from '../../bootstrap'
import { AppLink, IconButton, Note, Segmented, pluralize } from '../../patterns'
import { LeaveGuard } from '../../patterns/leaveGuard'
import type { DataAppDetail } from '../data-app-detail/types'
import { ApiError } from '../../api/errors'
import { CodeWorkspace } from './CodeWorkspace'
import { FRAME } from './CodeView'
import { FullScreenLink } from './FullScreenLink'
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

function ExternalCode({ app }: { app: DataAppDetail }) {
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

function hasNoCode(app: DataAppDetail, session: CodeSession): boolean {
  return (
    !app.is_draft &&
    session.tree.isError &&
    session.tree.error instanceof ApiError &&
    session.tree.error.status === 404
  )
}

function CodeSummary({
  session,
  noCode,
  onOpen,
}: {
  session: CodeSession
  noCode: boolean
  onOpen: () => void
}) {
  const files = session.tree.data?.entries.filter((entry) => entry.status !== 'D').length
  const changed = session.isDraft ? (session.changes.data?.files.length ?? 0) : 0
  const facts = noCode
    ? ['No code yet']
    : session.tree.isError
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

function NoCodeYet({ pushAccess, onHide }: { pushAccess?: ReactNode; onHide: () => void }) {
  return (
    <div
      className="tw:flex tw:min-w-0 tw:flex-col tw:overflow-hidden tw:border tw:border-border"
      style={FRAME}
    >
      <div className="tw:flex tw:items-center tw:gap-2 tw:border-b tw:border-border tw:px-3 tw:py-2">
        <span className="tw:text-sm tw:font-medium">No code yet</span>
        <div className="tw:ml-auto">
          <HideCode onHide={onHide} />
        </div>
      </div>
      <div className="tw:p-3">
        {pushAccess ?? (
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            The app&apos;s owner pushes the first version of its code from their computer.
          </p>
        )}
      </div>
    </div>
  )
}

function HideCode({ onHide }: { onHide: () => void }) {
  return (
    <IconButton label="Hide code" variant="invisible" size="icon-sm" onClick={onHide}>
      <ChevronUp aria-hidden size={16} />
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
  pushAccess,
}: {
  api: ApiClient
  app: DataAppDetail
  active: boolean
  pushAccess?: ReactNode
}) {
  const navigate = useNavigate()
  const onDraftCreated = useCallback(
    (draftSlug: string, path: string) => {
      void navigate({
        to: '/apps/detail/$slug',
        params: { slug: draftSlug },
        search: path ? { file: path } : {},
      })
    },
    [navigate],
  )
  const initialPath = new URLSearchParams(window.location.search).get('file') ?? ''
  const session = useCodeSession({
    api,
    app,
    slug: app.slug,
    active,
    othersReadOnly: true,
    initialPath,
    onDraftCreated,
  })
  const email = myEmail()
  const myDraft = !app.is_draft
    ? app.drafts?.find((draft) => isMyDraftBranch(draft.branch, email))
    : undefined
  const [view, setView] = useState<'code' | 'changes'>('code')
  const [editorOpen, setEditorOpen] = useState(Boolean(initialPath))
  const noCode = hasNoCode(app, session)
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
          void navigate({ to: '/apps/detail/$slug', params: { slug: session.liveSlug } })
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
      {!editorOpen ? (
        <CodeSummary session={session} noCode={noCode} onOpen={() => setEditorOpen(true)} />
      ) : noCode ? (
        <NoCodeYet pushAccess={pushAccess} onHide={() => setEditorOpen(false)} />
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
                  href: `/apps/detail/${myDraft.slug}?file=${encodeURIComponent(session.openPath)}`,
                }}
              >
                You have a draft of this app: {myDraft.slug}
              </Note>
            ) : null
          }
          switcher={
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
          }
          actions={
            <>
              <HideCode onHide={() => setEditorOpen(false)} />
              <FullScreenLink slug={session.slug} path={session.openPath} />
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
}: {
  api: ApiClient
  app: DataAppDetail
  below?: ReactNode
  active?: boolean
}) {
  return (
    <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-6">
      {app.repo_mode === 'external' ? (
        <>
          <ExternalCode app={app} />
          {below}
        </>
      ) : (
        <InternalCode api={api} app={app} active={active} pushAccess={below} />
      )}
    </div>
  )
}
