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
import {
  isAlreadyPublished,
  pagesNoun,
  partialHeadline,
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

  const base = useQuery({
    queryKey: KEYS.base(artifactId ?? '', pageId, baseVersion ?? 0),
    queryFn: () => api.baseVersion(artifactId ?? '', baseVersion ?? 0),
    enabled: artifactId !== null && baseVersion !== null && homeFields,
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
          ...(homeFields && summaryTouched ? { summary } : {}),
          ...(homeFields && keywordsTouched ? { keywords: parseKeywords(keywords) } : {}),
        },
        subpage ? () => Promise.resolve(null) : (captureCover ?? (() => Promise.resolve(null))),
      )
    },
    onSuccess: (result) => {
      setDone(result)
      onPublished(result)
    },
    onError: (error) => {
      if (errorCode(error) === 'base_not_head') onBehind(errorBody(error).base_deleted === true)
    },
    meta: { errorShownInline: true },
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
    !['base_not_head', 'finalized', 'publish_in_progress', 'pages_invalid'].includes(code)
      ? isNetworkError(publish.error)
        ? 'The connection dropped. Press Publish again; it is never published twice.'
        : readableError(publish.error, 'Could not publish')
      : undefined

  if (done) {
    const details = subpage
      ? `/artifacts/${encodeURIComponent(done.artifact_id)}?page=${encodeURIComponent(done.page_id ?? pageId)}`
      : `/artifacts/${encodeURIComponent(done.artifact_id)}`
    const opened = subpage ? (done.url ?? details) : details
    const label = !subpage ? 'Open the artifact' : done.url ? 'Open the page' : 'Details'
    const left = unpublishedPages(done, pageTitles ?? {})
    const pageCount = done.pages?.length ?? 0
    const partial = done.status === 'partial'
    return (
      <DialogShell
        open
        title={partial ? partialHeadline(left.length) : 'Published'}
        body={
          subpage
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
        {partial && (
          <Note
            heading="These pages are still drafts"
            items={left.map((page) => ({
              id: page.id,
              tone: 'warn' as const,
              title: page.title,
              detail: page.reason,
            }))}
          >
            Their text is kept. Fix the reason, then try again, or publish them later.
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
      initialFocusId={homeFields ? 'editor-publish-summary' : undefined}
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
      {already && (
        <Note tone="neutral">Already published. Make a change to publish a new version.</Note>
      )}
      {invalid.length > 0 && (
        <Note
          heading="Some pages cannot be published yet"
          items={invalid.map((page) => ({
            id: page.working_copy_id,
            tone: 'danger' as const,
            title: page.title ?? pageTitles?.[page.working_copy_id] ?? 'Untitled page',
            detail: page.message ?? 'Not valid.',
          }))}
        >
          Nothing new was published. Fix or discard them, then publish again.
        </Note>
      )}
      {homeFields && open.length > 0 && (
        <Note
          tone="neutral"
          heading={`${open.length} open ${open.length === 1 ? 'comment' : 'comments'}`}
        >
          Publishing does not close them.
        </Note>
      )}
      {homeFields && (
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
            <Label htmlFor="editor-publish-keywords">
              Keywords (optional, separated by commas)
            </Label>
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
