import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { ToastStack, useToasts } from '../../components/Toaster'
import { digestsApi } from './api'
import { ConfirmDeleteModal } from './ConfirmDeleteModal'
import { DigestTable } from './DigestTable'
import { EditDigestModal } from './EditDigestModal'
import type { DigestDetail, DigestFormValues, DigestPreview } from './types'

// Legacy quirk kept on purpose: the Jinja page renders this subtitle through
// `| safe`, so the browser parses the literal `<slug>` as an unknown tag and
// the visible text reads "ka_.md". Plan B's parity gate compares rendered DOM,
// so the React twin reproduces the quirk instead of fixing it here (TCRD
// follow-up: fix both twins in one change once the page is flipped).
const SUBTITLE_HTML =
  'Admin-defined digest documents the scheduler regenerates with an LLM whenever their source collections change. Delivered to analysts as .claude/rules/ka_<slug>.md on agnes pull.'

const QUERY_KEY = ['knowledge-digests'] as const

/** One save as it was submitted: what it writes, and which open form asked. */
interface SaveRequest {
  values: DigestFormValues
  target: DigestDetail | null
  claim: number
}

export function KnowledgeDigestsPage({ api }: { api: ApiClient }) {
  const client = useMemo(() => digestsApi(api), [api])
  const queryClient = useQueryClient()
  const { toasts, toast } = useToasts()
  const [filter, setFilter] = useState('')
  const [editOpen, setEditOpen] = useState(false)
  const [editing, setEditing] = useState<DigestDetail | null>(null)
  const [deleting, setDeleting] = useState<DigestPreview | null>(null)
  // Which form-opening request the form on screen belongs to. Every opener —
  // and every dismissal — claims the next number; a detail GET or a save that
  // resolves after the user has asked for something else no longer holds the
  // claim, and whatever it wanted to do to the modal is dropped. Without it a
  // slow reply opens the wrong digest over whatever the user is already
  // editing, and a Save then writes to that id.
  const openRequest = useRef(0)

  const digests = useQuery({ queryKey: QUERY_KEY, queryFn: client.list })
  const collections = useQuery({ queryKey: ['collections'], queryFn: client.collections })

  useEffect(() => {
    if (collections.error)
      toast('Failed to load collections: ' + collections.error.message, 'error')
  }, [collections.error, toast])
  useEffect(() => {
    if (digests.error) toast('Failed to load digests: ' + digests.error.message, 'error')
  }, [digests.error, toast])

  const invalidate = () => queryClient.invalidateQueries({ queryKey: QUERY_KEY })

  const save = useMutation({
    mutationFn: ({ values, target }: SaveRequest) =>
      target
        ? client.update(target.id, {
            title: values.title,
            instructions: values.instructions,
            source_corpus_ids: values.source_corpus_ids,
          })
        : client.create({
            slug: values.slug,
            title: values.title,
            instructions: values.instructions,
            source_corpus_ids: values.source_corpus_ids,
          }),
    // Reported for the digest that was submitted, not for whatever is on screen
    // now: the form stays dismissible while the request runs, so by the time one
    // save answers the admin may be editing a different digest — or a newer form
    // may hold unsaved edits that reopening would discard. Only the form that
    // asked for this save closes. Refreshing the list is about the table, not the
    // modal, so it happens either way.
    onSuccess: (_result, { target, claim }: SaveRequest) => {
      toast(target ? 'Digest updated' : 'Digest created', 'success')
      if (claim === openRequest.current) setEditOpen(false)
      void invalidate()
    },
    onError: (e: Error) => toast('Save failed: ' + e.message, 'error'),
  })

  const remove = useMutation({
    mutationFn: (id: string) => client.remove(id),
    // The modal stays dismissible while the request runs, so by the time one
    // delete answers the admin may have opened a confirmation for a different
    // digest: only the deletion still on screen closes it. Refreshing the list
    // is about the table, not the modal, so it happens either way.
    onSuccess: (_result, id) => {
      toast('Digest deleted', 'success')
      setDeleting((current) => (current?.id === id ? null : current))
      void invalidate()
    },
    onError: (e: Error) => toast('Delete failed: ' + e.message, 'error'),
  })

  // Same order as the legacy `saveDigest()`: title → instructions → (create only) slug.
  const onSave = (raw: DigestFormValues) => {
    const values = {
      ...raw,
      title: raw.title.trim(),
      slug: raw.slug.trim(),
      instructions: raw.instructions.trim(),
    }
    if (!values.title) return toast('Title is required', 'error')
    if (!values.instructions) return toast('Instructions are required', 'error')
    if (!editing && !values.slug) return toast('Slug is required', 'error')
    save.mutate({ values, target: editing, claim: openRequest.current })
  }

  const openCreate = () => {
    openRequest.current += 1
    setEditing(null)
    setEditOpen(true)
  }
  // The detail GET is invisible to users and makes the form independent of
  // whether the list preview carries `instructions`.
  const openEdit = (d: DigestPreview) => {
    const claim = (openRequest.current += 1)
    client.get(d.id).then(
      (detail) => {
        if (claim !== openRequest.current) return
        setEditing(detail)
        setEditOpen(true)
      },
      (e: Error) => {
        if (claim !== openRequest.current) return
        toast('Failed to load digest: ' + e.message, 'error')
      },
    )
  }
  // Dismissing the form gives up any form-opening request still in flight too:
  // the admin asked for no modal, and a detail GET that answers afterwards must
  // not put one back on screen.
  const closeEdit = useCallback(() => {
    openRequest.current += 1
    setEditOpen(false)
  }, [])
  const closeConfirm = useCallback(() => setDeleting(null), [])

  // Whether the request still running is the one THIS modal asked for. React
  // Query reports one pending flag per mutation, not per form, and both modals
  // stay dismissible while a request runs — so an admin who dismisses a slow
  // save and opens another digest would find the new form's Save disabled by a
  // request that has nothing to do with it. Comparing the in-flight request's
  // own claim (and the delete's own id) against what is on screen keeps the
  // duplicate-submit guard for the modal that asked, and only for that one.
  const savingThisForm = save.isPending && save.variables?.claim === openRequest.current
  const deletingThisDigest = remove.isPending && remove.variables === deleting?.id

  const items = digests.data ?? []
  const showLoading = digests.isPending || !!digests.error
  const loadingText = digests.error
    ? 'Failed to load: ' + digests.error.message
    : 'Loading digests…'

  return (
    <>
      <div className="knowledge-digests-page">
        <section className="page-header page-header--plain">
          <div className="page-header__main">
            <div className="page-header__eyebrow">Agent Experience</div>
            <h1 className="page-header__title">Knowledge digests</h1>
            <p
              className="page-header__subtitle"
              dangerouslySetInnerHTML={{ __html: SUBTITLE_HTML }}
            />
          </div>
        </section>

        <p className="kd-pointer">
          Access to a digest's content is granted like any other resource — grants are managed on
          the <a href="/admin/access">Access workspace</a> (Maintained digests block).
        </p>

        <div className="kd-toolbar">
          <input
            id="kd-search"
            type="search"
            className="kd-search"
            placeholder="Filter by slug or title…"
            aria-label="Filter by slug or title"
            autoComplete="off"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          />
          <button
            type="button"
            className="btn btn-primary"
            id="open-create-btn"
            onClick={openCreate}
          >
            + New digest
          </button>
        </div>

        <DigestTable
          digests={items}
          filter={filter}
          loading={showLoading}
          loadingText={loadingText}
          onEdit={openEdit}
          onDelete={setDeleting}
        />
      </div>

      <EditDigestModal
        open={editOpen}
        editing={editing}
        collections={collections.data ?? []}
        saving={savingThisForm}
        onClose={closeEdit}
        onSave={onSave}
      />
      <ConfirmDeleteModal
        open={deleting !== null}
        title={deleting?.title ?? ''}
        deleting={deletingThisDigest}
        onClose={closeConfirm}
        onConfirm={() => deleting && remove.mutate(deleting.id)}
      />
      <ToastStack toasts={toasts} />
    </>
  )
}
