import { Button, FormGroup, Label } from '@keboola/design'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useEffect, useState, type MutableRefObject } from 'react'
import { Note } from '../../patterns'
import { DialogShell } from '../../patterns/DialogShell'
import {
  errorBody,
  errorCode,
  isNetworkError,
  KEYS,
  readableError,
  type EditorApi,
  type Published,
} from './api'
import { publishWithCover } from './coverCapture'
import { pluralWord, pluralize } from '../../patterns/pluralize'
import {
  failedCount,
  isAlreadyPublished,
  pagesNoun,
  partialHeadline,
  readableReason,
  unpublishedPages,
} from './documentPages'

function parseKeywords(text: string): string[] {
  return text
    .split(',')
    .map((word) => word.trim())
    .filter(Boolean)
}

export interface PublishMemo {
  summary: string
  keywords: string
  summaryTouched: boolean
  keywordsTouched: boolean
}

export interface PublishTarget {
  id: string
  artifactId: string | null
  pageId: string | null
  baseVersion: number | null
  revision: number
  publishedRevision: number | null
  parentId?: string | null
  pendingPages?: number
}

export function PublishDialog({
  api,
  target,
  memo,
  onPublished,
  onKeepEditing,
  onBehind,
  onClose,
  captureCover,
  pageTitles,
  onOpenPage,
}: {
  api: EditorApi
  target: PublishTarget
  memo: MutableRefObject<PublishMemo>
  onPublished: (result: Published) => void
  onKeepEditing: () => void
  onBehind: (baseDeleted: boolean) => void
  onClose: () => void
  captureCover?: () => Promise<string | null>
  pageTitles?: Readonly<Record<string, string>>
  onOpenPage?: (workingCopyId: string) => void
}) {
  const [summary, setSummary] = useState(memo.current.summary)
  const [keywords, setKeywords] = useState(memo.current.keywords)
  const [summaryTouched, setSummaryTouched] = useState(memo.current.summaryTouched)
  const [keywordsTouched, setKeywordsTouched] = useState(memo.current.keywordsTouched)
  const [done, setDone] = useState<Published | null>(null)
  const { artifactId, baseVersion, pageId } = target
  const subpage = pageId !== null
  const parentId = target.parentId ?? null
  const pendingPages = target.pendingPages ?? 0
  const homeFields = !subpage && parentId === null
  const metadataFields = parentId === null

  const base = useQuery({
    queryKey: KEYS.base(artifactId ?? '', pageId, baseVersion ?? 0),
    queryFn: () => api.baseVersion(artifactId ?? '', baseVersion ?? 0, pageId),
    enabled: artifactId !== null && baseVersion !== null && metadataFields,
  })
  const comments = useQuery({
    queryKey: KEYS.comments(artifactId ?? ''),
    queryFn: () => api.openComments(artifactId ?? ''),
    enabled: artifactId !== null && homeFields,
    staleTime: 0,
  })

  useEffect(() => {
    if (!base.data) return
    if (!summaryTouched) setSummary(base.data.summary ?? '')
    if (!keywordsTouched) setKeywords((base.data.keywords ?? []).join(', '))
  }, [base.data, summaryTouched, keywordsTouched])

  const publish = useMutation({
    mutationFn: async () => {
      if (parentId !== null) {
        const root = await api.get(parentId)
        return api.publish(parentId, {
          revision: root.revision,
          initiating_page: { working_copy_id: target.id, revision: target.revision },
        })
      }
      return publishWithCover(
        (body) => api.publish(target.id, body),
        {
          revision: target.revision,
          ...(metadataFields && summaryTouched ? { summary } : {}),
          ...(metadataFields && keywordsTouched ? { keywords: parseKeywords(keywords) } : {}),
        },
        subpage ? () => Promise.resolve(null) : (captureCover ?? (() => Promise.resolve(null))),
      )
    },
    onSuccess: (result) => {
      setDone(result)
      onPublished(result)
    },
    onError: (error) => {
      if (errorCode(error) === 'base_not_head' && parentId === null)
        onBehind(errorBody(error).base_deleted === true)
    },
    meta: { success: { inPlace: true }, errorShownInline: true },
  })

  const code = publish.isError ? errorCode(publish.error) : ''
  const open = comments.data?.data ?? []
  const already = isAlreadyPublished({
    revision: target.revision,
    publishedRevision: target.publishedRevision,
    pendingPages,
  })
  const invalid = code === 'pages_invalid' ? (errorBody(publish.error).pages ?? []) : []
  const error =
    publish.isError &&
    !['base_not_head', 'finalized', 'publish_in_progress', 'pages_invalid'].includes(code) &&
    !(code === 'base_not_head' && parentId !== null)
      ? isNetworkError(publish.error)
        ? 'The connection dropped. Press Publish again; it is never published twice.'
        : readableError(publish.error, 'Could not publish')
      : undefined

  const openAction = (id: string) =>
    onOpenPage ? { label: 'Open page', onClick: () => onOpenPage(id) } : undefined
  const problems = (
    <>
      {code === 'finalized' && (
        <Note tone="warn" heading="This artifact is final">
          Reopen it as a draft on the artifact page, then publish again.
        </Note>
      )}
      {code === 'publish_in_progress' && (
        <Note tone="neutral">
          The last publish is still finishing. Try again in a few seconds, or change the text a
          little, which lets you publish it again.
        </Note>
      )}
      {code === 'base_not_head' && parentId !== null && (
        <Note
          tone="warn"
          heading="The homepage of this document changed elsewhere"
          action={
            onOpenPage
              ? { label: 'Open the homepage', onClick: () => onOpenPage(parentId) }
              : undefined
          }
        >
          Open the homepage to review the newer version, then publish again.
        </Note>
      )}
      {invalid.length > 0 && (
        <Note
          heading="Some pages cannot be published yet"
          items={invalid.map((page) => ({
            id: page.working_copy_id,
            tone: 'danger' as const,
            title: page.title ?? pageTitles?.[page.working_copy_id] ?? 'Untitled page',
            detail: readableReason(page),
            action: openAction(page.working_copy_id),
          }))}
        >
          Nothing new was published. The pages are saved as drafts. Fix what is listed, then choose
          Publish again.
        </Note>
      )}
    </>
  )

  if (done) {
    const details = subpage
      ? `/artifacts/${encodeURIComponent(done.artifact_id)}?page=${encodeURIComponent(done.page_id ?? pageId)}`
      : `/artifacts/${encodeURIComponent(done.artifact_id)}`
    const opened = subpage ? (done.url ?? details) : details
    const label = !subpage ? 'Open the artifact' : done.url ? 'Open the page' : 'Details'
    const left = unpublishedPages(done, pageTitles ?? {})
    const pageCount = done.pages?.length ?? 0
    const partial = done.status === 'partial'
    const failedPages = left.filter((page) => page.kind === 'failed')
    const notices = done.notices ?? []
    const newerPages = left.filter((page) => page.kind === 'newer')
    return (
      <DialogShell
        open
        title={partial ? partialHeadline(failedCount(left)) : 'Published'}
        body={
          done.pinned && done.head_version != null && done.head_version !== done.version
            ? `Version ${done.version} is published. Readers still see version ${done.head_version}, which is pinned as the current one; make version ${done.version} current under Versions when it’s ready.`
            : subpage
              ? `Version ${done.version} of this page is live.`
              : pageCount > 0 && !partial
                ? `Version ${done.version} is live, with its ${pageCount} ${pagesNoun(pageCount)}.`
                : `Version ${done.version} is live.`
        }
        onDismiss={onKeepEditing}
        error={error}
        actions={
          <>
            <Button type="button" variant="invisible" onClick={onKeepEditing}>
              Keep editing
            </Button>
            {partial && (
              <Button
                type="button"
                variant="secondary"
                disabled={publish.isPending}
                onClick={() => publish.mutate()}
              >
                {publish.isPending ? 'Publishing…' : 'Try the pages again'}
              </Button>
            )}
            <Button type="button" variant="primary" onClick={() => window.location.assign(opened)}>
              {label}
            </Button>
          </>
        }
      >
        {problems}
        {notices.map((notice) => (
          <Note key={notice.code} tone="warn">
            {notice.message}
          </Note>
        ))}
        {failedPages.length > 0 && (
          <Note
            heading="Pages that need attention"
            items={failedPages.map((page) => ({
              id: page.id,
              tone: 'warn' as const,
              title: page.title,
              detail: page.reason,
              action: openAction(page.id),
            }))}
          >
            The pages are saved as drafts. Fix what is listed, then choose Try the pages again.
          </Note>
        )}
        {newerPages.length > 0 && (
          <Note
            heading="Pages with newer edits"
            items={newerPages.map((page) => ({
              id: page.id,
              tone: 'neutral' as const,
              title: page.title,
              detail: page.reason,
              action: openAction(page.id),
            }))}
          >
            Open the page and publish it on its own to put the newer edits live.
          </Note>
        )}
      </DialogShell>
    )
  }

  return (
    <DialogShell
      open
      title="Publish"
      body={
        subpage
          ? 'This publishes a new version of this page. Readers of the artifact see it right away.'
          : pendingPages > 0
            ? `Publishes the document and its ${pendingPages} ${pagesNoun(pendingPages)}.`
            : artifactId
              ? 'This publishes a new version. People with the link see it right away.'
              : 'This publishes the document as a new artifact. Sharing is set on the artifact page afterwards.'
      }
      onDismiss={onClose}
      initialFocusId={metadataFields ? 'editor-publish-summary' : undefined}
      error={error}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="button"
            variant="primary"
            disabled={publish.isPending}
            disabledReason={already ? 'This revision is already published.' : undefined}
            onClick={() => publish.mutate()}
          >
            {publish.isPending
              ? 'Publishing…'
              : code === 'publish_in_progress' || code === 'document_publishing'
                ? 'Try again'
                : 'Publish'}
          </Button>
        </>
      }
    >
      {problems}
      {already && (
        <Note tone="neutral">Already published. Make a change to publish a new version.</Note>
      )}
      {homeFields && open.length > 0 && (
        <Note tone="neutral">
          {`${pluralize(open.length, 'open comment')}. Publishing doesn’t close ${pluralWord(open.length, 'it', 'them')}.`}
        </Note>
      )}
      {metadataFields && (
        <>
          <FormGroup>
            <Label htmlFor="editor-publish-summary">What changed (optional)</Label>
            <FormGroup.Textarea
              id="editor-publish-summary"
              minRows={3}
              value={summary}
              onValueChange={(next) => {
                setSummary(next)
                setSummaryTouched(true)
                memo.current = { ...memo.current, summary: next, summaryTouched: true }
              }}
            />
          </FormGroup>
          <FormGroup>
            <Label htmlFor="editor-publish-keywords">Tags (optional, separated by commas)</Label>
            <FormGroup.TextInput
              id="editor-publish-keywords"
              value={keywords}
              autoComplete="off"
              onValueChange={(next) => {
                setKeywords(next)
                setKeywordsTouched(true)
                memo.current = { ...memo.current, keywords: next, keywordsTouched: true }
              }}
            />
          </FormGroup>
        </>
      )}
    </DialogShell>
  )
}
