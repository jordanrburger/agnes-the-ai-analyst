import { useNavigate } from '@tanstack/react-router'
import { useCallback, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { readBootstrap } from '../../bootstrap'
import { AppLink, Note, Segmented } from '../../patterns'
import { LeaveGuard } from '../../patterns/leaveGuard'
import type { DataAppDetail } from '../data-app-detail/types'
import { CodeWorkspace } from './CodeWorkspace'
import { FullScreenLink } from './FullScreenLink'
import { isMyDraftBranch } from './draftBranch'
import { PublishControl } from './PublishDialog'
import { useCodeSession } from './useCodeSession'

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
}: {
  api: ApiClient
  app: DataAppDetail
  active: boolean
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
  return (
    <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-4">
      <LeaveGuard
        dirty={session.dirty}
        copy={{
          title: 'Discard unsaved edits?',
          body: 'Edits you have not saved will be lost.',
          confirmLabel: 'Discard',
        }}
      />
      {myDraft ? (
        <Note
          tone="neutral"
          action={{
            label: 'Open your draft',
            href: `/apps/detail/${myDraft.slug}?file=${encodeURIComponent(session.openPath)}`,
          }}
        >
          You have a draft of this app: {myDraft.slug}
        </Note>
      ) : null}
      <CodeWorkspace
        session={session}
        view={view}
        isDraft={Boolean(app.is_draft) || session.slug !== app.slug}
        onOpenFile={() => setView('code')}
        askAgnes={{ kind: 'link', href: `/chat?data_app=${encodeURIComponent(session.slug)}` }}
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
            <FullScreenLink slug={session.slug} path={session.openPath} />
            <PublishControl
              session={session}
              onPublished={(result) => {
                if (result.draft_removed)
                  void navigate({ to: '/apps/detail/$slug', params: { slug: session.liveSlug } })
              }}
            />
          </>
        }
      />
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
        <ExternalCode app={app} />
      ) : (
        <InternalCode api={api} app={app} active={active} />
      )}
      {below}
    </div>
  )
}
