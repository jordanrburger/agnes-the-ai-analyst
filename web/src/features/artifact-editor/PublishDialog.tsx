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
}: {
  api: EditorApi
  target: PublishTarget
  memo: MutableRefObject<PublishMemo>
  onPublished: (result: Published) => void
  onKeepEditing: () => void
  onBehind: (baseDeleted: boolean) => void
  onClose: () => void
  captureCover?: () => Promise<string | null>
}) {
  const [summary, setSummary] = useState(memo.current.summary)
  const [keywords, setKeywords] = useState(memo.current.keywords)
  const [summaryTouched, setSummaryTouched] = useState(memo.current.summaryTouched)
  const [keywordsTouched, setKeywordsTouched] = useState(memo.current.keywordsTouched)
  const [done, setDone] = useState<Published | null>(null)
  const { artifactId, baseVersion, pageId } = target
  const subpage = pageId !== null

  const base = useQuery({
    queryKey: KEYS.base(artifactId ?? '', pageId, baseVersion ?? 0),
    queryFn: () => api.baseVersion(artifactId ?? '', baseVersion ?? 0),
    enabled: artifactId !== null && baseVersion !== null && !subpage,
  })
  const comments = useQuery({
    queryKey: KEYS.comments(artifactId ?? ''),
    queryFn: () => api.openComments(artifactId ?? ''),
    enabled: artifactId !== null && !subpage,
    staleTime: 0,
  })

  useEffect(() => {
    if (!base.data) return
    if (!summaryTouched) setSummary(base.data.summary ?? '')
    if (!keywordsTouched) setKeywords((base.data.keywords ?? []).join(', '))
  }, [base.data, summaryTouched, keywordsTouched])

  const publish = useMutation({
    mutationFn: () =>
      publishWithCover(
        (body) => api.publish(target.id, body),
        {
          revision: target.revision,
          ...(!subpage && summaryTouched ? { summary } : {}),
          ...(!subpage && keywordsTouched ? { keywords: parseKeywords(keywords) } : {}),
        },
        subpage ? () => Promise.resolve(null) : (captureCover ?? (() => Promise.resolve(null))),
      ),
    onSuccess: (result) => {
      setDone(result)
      onPublished(result)
    },
    onError: (error) => {
      if (errorCode(error) === 'base_not_head') onBehind(errorBody(error).base_deleted === true)
    },
    meta: { errorShownInline: true },
  })

  if (done) {
    const details = subpage
      ? `/artifacts/${encodeURIComponent(done.artifact_id)}?page=${encodeURIComponent(done.page_id ?? pageId)}`
      : `/artifacts/${encodeURIComponent(done.artifact_id)}`
    const opened = subpage ? (done.url ?? details) : details
    const label = !subpage ? 'Open the artifact' : done.url ? 'Open the page' : 'Details'
    return (
      <DialogShell
        open
        title="Published"
        body={
          subpage
            ? `Version ${done.version} of this page is live.`
            : `Version ${done.version} is live.`
        }
        onDismiss={onKeepEditing}
        actions={
          <>
            <Button type="button" variant="invisible" onClick={onKeepEditing}>
              Keep editing
            </Button>
            <Button type="button" variant="primary" onClick={() => window.location.assign(opened)}>
              {label}
            </Button>
          </>
        }
      />
    )
  }

  const code = publish.isError ? errorCode(publish.error) : ''
  const open = comments.data?.data ?? []
  const already = target.publishedRevision === target.revision
  const error =
    publish.isError && !['base_not_head', 'finalized', 'publish_in_progress'].includes(code)
      ? isNetworkError(publish.error)
        ? 'The connection dropped. Press Publish again; it is never published twice.'
        : readableError(publish.error, 'Could not publish')
      : undefined

  return (
    <DialogShell
      open
      title="Publish"
      body={
        subpage
          ? 'This publishes a new version of this page. Readers of the artifact see it right away.'
          : artifactId
            ? 'This publishes a new version. People with the link see it right away.'
            : 'This publishes the document as a new artifact. Sharing is set on the artifact page afterwards.'
      }
      onDismiss={onClose}
      initialFocusId={subpage ? undefined : 'editor-publish-summary'}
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
              : code === 'publish_in_progress'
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
      {!subpage && open.length > 0 && (
        <Note
          tone="neutral"
          heading={`${open.length} open ${open.length === 1 ? 'comment' : 'comments'}`}
        >
          Publishing does not close them.
        </Note>
      )}
      {!subpage && (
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
