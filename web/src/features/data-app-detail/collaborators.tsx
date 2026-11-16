import { AlertModal, Badge, Button, Select, TextInput } from '@keboola/design'
import { Users } from '@keboola/design/icons'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import { toast } from '../../patterns/toast'
import { asCollaboratorConfirmation, dataAppDetailApi } from './api'
import { COLLABORATORS_QUERY_KEY } from './keys'
import type { DataAppCollaborator } from './types'

type Principal = { type: 'user' | 'group'; id: string }

const toPrincipals = (rows: DataAppCollaborator[]): Principal[] =>
  rows.map((r) => ({ type: r.type, id: r.id }))

export function collaboratorLabel(c: DataAppCollaborator): string {
  return c.type === 'user' ? (c.email ?? c.name ?? c.id) : (c.label ?? c.name ?? c.id)
}

export function useCollaborators(api: ApiClient, slug: string, enabled = true) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  return useQuery({
    queryKey: COLLABORATORS_QUERY_KEY(slug),
    queryFn: () => client.collaborators(slug),
    enabled,
  })
}

export function CollaboratorsEditor({ api, slug }: { api: ApiClient; slug: string }) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const list = useCollaborators(api, slug)
  const groups = useQuery({
    queryKey: ['share-dialog', 'groups'],
    queryFn: async () => {
      const { data, error } = await api.GET('/api/sharing/groups')
      if (error || !data) throw new Error('groups')
      return data as { id: string; name: string; is_everyone: boolean }[]
    },
  })
  const [email, setEmail] = useState('')
  const [groupId, setGroupId] = useState<string | null>(null)
  const [pending, setPending] = useState<{ next: Principal[]; message: string } | null>(null)

  const save = useMutation({
    mutationFn: ({ next, confirm }: { next: Principal[]; confirm: boolean }) =>
      client.setCollaborators(slug, next, confirm),
    onSuccess: (data) => {
      queryClient.setQueryData(COLLABORATORS_QUERY_KEY(slug), data)
      setPending(null)
      setEmail('')
      setGroupId(null)
      toast('Can-edit list saved', 'success')
    },
    onError: (e: unknown, vars) => {
      const message = asCollaboratorConfirmation(e)
      if (message && !vars.confirm) {
        setPending({ next: vars.next, message })
        return
      }
      setPending(null)
      toast.error(humanError(e))
    },
  })

  const rows = list.data?.collaborators ?? []
  const current = toPrincipals(rows)
  const groupItems = (groups.data ?? [])
    .filter((g) => !g.is_everyone)
    .map((g) => ({ value: g.id, label: g.name }))
  const busy = save.isPending

  return (
    <section aria-labelledby="dda-can-edit" className="tw:mt-6 tw:flex tw:flex-col tw:gap-2">
      <h3
        id="dda-can-edit"
        className="tw:m-0 tw:text-xs tw:font-semibold"
        style={{ color: 'var(--ds-text-secondary)' }}
      >
        Can edit
      </h3>
      <p className="tw:m-0 tw:text-xs" style={{ color: 'var(--ds-text-muted)' }}>
        Collaborators can open the app and change it: deploy, settings, secrets, files and tables.
        They can also share it and add other collaborators, but cannot delete it.
      </p>
      {list.isError && <p className="tw:m-0 tw:text-sm">The can-edit list could not be loaded.</p>}
      <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0">
        {rows.length === 0 && !list.isPending && (
          <li className="tw:text-sm" style={{ color: 'var(--ds-text-secondary)' }}>
            Only the owner and admins can change this app.
          </li>
        )}
        {rows.map((c) => (
          <li
            key={`${c.type}:${c.id}`}
            className="tw:flex tw:items-center tw:justify-between tw:gap-2 tw:py-1"
          >
            <span className="tw:flex tw:items-center tw:gap-2 tw:text-sm">
              <Users aria-hidden size={14} />
              <span style={{ overflowWrap: 'anywhere' }}>{collaboratorLabel(c)}</span>
              <Badge variant="pill" color="gray-inverse">
                {c.type === 'user' ? 'Person' : 'Group'}
              </Badge>
            </span>
            <Button
              type="button"
              size="small"
              variant="invisible"
              disabled={busy}
              aria-label={`Remove ${collaboratorLabel(c)} from can edit`}
              onClick={() =>
                save.mutate({
                  next: current.filter((p) => !(p.type === c.type && p.id === c.id)),
                  confirm: false,
                })
              }
            >
              Remove
            </Button>
          </li>
        ))}
      </ul>
      <form
        className="tw:flex tw:items-end tw:gap-2"
        onSubmit={(e) => {
          e.preventDefault()
          const value = email.trim()
          if (!value) return
          save.mutate({ next: [...current, { type: 'user', id: value }], confirm: false })
        }}
      >
        <TextInput
          aria-label="Email of a person who can edit"
          type="email"
          value={email}
          onValueChange={setEmail}
          placeholder="Add a person by email"
        />
        <Button
          type="submit"
          variant="secondary"
          disabled={busy}
          disabledReason={email.trim() ? undefined : 'Enter an email.'}
        >
          Add person
        </Button>
      </form>
      <div className="tw:flex tw:items-end tw:gap-2">
        <Select
          aria-label="Group who can edit"
          items={groupItems}
          value={groupId ?? undefined}
          placeholder="Add a group"
          onValueChange={(v) => setGroupId(v ?? null)}
        />
        <Button
          type="button"
          variant="secondary"
          disabled={busy}
          disabledReason={groupId ? undefined : 'Pick a group.'}
          onClick={() =>
            groupId &&
            save.mutate({ next: [...current, { type: 'group', id: groupId }], confirm: false })
          }
        >
          Add group
        </Button>
      </div>
      <AlertModal
        open={pending !== null}
        onOpenChange={(next) => !next && setPending(null)}
        onConfirm={() => {
          if (pending) save.mutate({ next: pending.next, confirm: true })
        }}
      >
        <AlertModal.Content
          variant="danger"
          title="Give them access to the owner's data?"
          confirmLabel="Add anyway"
          cancelLabel="Cancel"
        >
          {pending?.message}
        </AlertModal.Content>
      </AlertModal>
    </section>
  )
}
