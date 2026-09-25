import { createFileRoute } from '@tanstack/react-router'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ToastStack, useToasts } from '../../components/Toaster'
import { ConfirmAction, IndexPage } from '../../patterns'
import { digestsApi } from '../../features/knowledge-digests/api'
import {
  digestRowActions,
  DIGEST_COLUMNS,
  matchesFilter,
} from '../../features/knowledge-digests/columns'
import { EditDigestModal } from '../../features/knowledge-digests/EditDigestModal'
import type {
  DigestDetail,
  DigestFormValues,
  DigestPreview,
} from '../../features/knowledge-digests/types'

// Legacy quirk kept on purpose: the Jinja page renders this subtitle through
// `| safe`, so the browser parses the literal `<slug>` as an unknown tag.
// Plan B's structural gate compares rendered text, so the React twin renders
// the same characters as plain, escaped JSX text instead of reproducing the
// HTML-injection mechanism (TCRD follow-up: fix both twins in one change once
// the page is flipped — Plan C "What comes after" item 8).
const SUBTITLE =
  'Admin-defined digest documents the scheduler regenerates with an LLM whenever their source collections change. Delivered to analysts as .claude/rules/ka_<slug>.md on agnes pull.'

const QUERY_KEY = ['knowledge-digests'] as const

// What a request in flight writes to — the digest, never the form that asked.
// Every create shares one slot: an unsaved digest has no id to tell two of them
// apart, and the legacy page guards them together too.
const saveTarget = (target: DigestDetail | null) => 'save:' + (target?.id ?? 'new')
const deleteTarget = (id: string) => 'delete:' + id
const without = (targets: readonly string[], one: string) => {
  const at = targets.indexOf(one)
  return at < 0 ? targets : [...targets.slice(0, at), ...targets.slice(at + 1)]
}

/** One save as it was submitted: what it writes, and which open form asked. */
interface SaveRequest {
  values: DigestFormValues
  target: DigestDetail | null
  claim: number
}

export const Route = createFileRoute('/admin/knowledge-digests')({
  component: KnowledgeDigestsRoute,
})

function KnowledgeDigestsRoute() {
  const { api } = Route.useRouteContext()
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
  // One entry per write in flight, so two requests for one digest are two
  // entries and the first to answer does not un-guard the second. React Query's
  // own `isPending`/`variables` cannot answer this: a `useMutation` reports
  // only its most recent request, so a second digest saving hides the first.
  const [writing, setWriting] = useState<readonly string[]>([])
  const beginWrite = useCallback((target: string) => {
    setWriting((current) => [...current, target])
  }, [])
  const endWrite = useCallback((target: string) => {
    setWriting((current) => without(current, target))
  }, [])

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
    onMutate: ({ target }: SaveRequest) => beginWrite(saveTarget(target)),
    onSettled: (_result, _error, { target }: SaveRequest) => endWrite(saveTarget(target)),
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
    onMutate: (id: string) => beginWrite(deleteTarget(id)),
    onSettled: (_result, _error, id: string) => endWrite(deleteTarget(id)),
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

  // Whether a request this button would RACE is still in flight. Both modals
  // stay dismissible while their request runs, so the question is about the
  // digest, not about the form: a save the admin dismissed must not disable a
  // form for some other digest, and a form reopened on the digest a pending
  // save is already writing must not be savable — two writes for one digest
  // race, and the older one can land last and overwrite the newer edits.
  const savingThisForm = writing.includes(saveTarget(editing))
  const deletingThisDigest = deleting !== null && writing.includes(deleteTarget(deleting.id))

  return (
    <IndexPage
      header={{ eyebrow: 'Agent Experience', title: 'Knowledge digests', subtitle: SUBTITLE }}
      intro={
        <p className="kd-pointer">
          Access to a digest's content is granted like any other resource — grants are managed on
          the <a href="/admin/access">Access workspace</a> (Maintained digests block).
        </p>
      }
      query={{
        data: digests.data,
        isPending: digests.isPending,
        isError: digests.isError,
        error: digests.error,
      }}
      search={{
        label: 'Filter by slug or title',
        placeholder: 'Filter by slug or title…',
        value: filter,
        onChange: setFilter,
        matches: matchesFilter,
      }}
      primaryAction={{ label: '+ New digest', onClick: openCreate }}
      body={{
        columns: DIGEST_COLUMNS,
        rowKey: (d) => d.id,
        rowActions: (d) => digestRowActions(d, openEdit, setDeleting),
        pinnedActions: true,
        messages: {
          loading: 'Loading digests…',
          empty: (
            <>
              <strong>No maintained digests yet</strong>
              <br />
              Click <strong>New digest</strong> to define your first one.
            </>
          ),
          nothingFound: `No matches for "${filter}"`,
          failed: digests.error ? 'Failed to load: ' + digests.error.message : undefined,
        },
      }}
    >
      <EditDigestModal
        open={editOpen}
        editing={editing}
        collections={collections.data ?? []}
        saving={savingThisForm}
        onClose={closeEdit}
        onSave={onSave}
      />
      <ConfirmAction
        open={deleting !== null}
        title="Delete digest?"
        body={
          deleting
            ? `Remove "${deleting.title}"? Any resource grants for it will also be removed.`
            : undefined
        }
        confirmLabel="Delete"
        busy={deletingThisDigest}
        onCancel={closeConfirm}
        onConfirm={() => deleting && remove.mutate(deleting.id)}
      />
      <ToastStack toasts={toasts} />
    </IndexPage>
  )
}
