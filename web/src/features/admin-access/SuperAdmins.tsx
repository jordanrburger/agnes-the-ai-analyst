import { Badge } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useState } from 'react'
import {
  ConfirmAction,
  IndexBody,
  Note,
  PersonPicker,
  ResourceName,
  StateView,
  type Column,
  type PersonOption,
} from '../../patterns'
import { toast } from '../../patterns/toast'
import { SUPER_ADMINS_KEY, type AccessApi, type SuperAdmin } from './api'

export interface SuperAdminsProps {
  client: AccessApi
  refresh: () => Promise<unknown>
}

const HOW: Record<string, string> = {
  super_admin: 'Added by a super admin',
  system_seed: 'First account on this instance',
  cli_break_glass: 'Added on the server',
}

function errorText(error: unknown) {
  return error instanceof Error ? error.message : String(error)
}

function howText(row: SuperAdmin): string {
  if (row.listed) return 'Listed in instance.yaml'
  return HOW[row.source ?? ''] ?? row.source ?? ''
}

export function SuperAdmins({ client, refresh }: SuperAdminsProps) {
  const queryClient = useQueryClient()
  const list = useQuery({ queryKey: SUPER_ADMINS_KEY, queryFn: client.superAdmins })
  const [busy, setBusy] = useState(false)
  const [removing, setRemoving] = useState<SuperAdmin | null>(null)
  const search = useCallback((q: string) => client.people(q), [client])
  const rows = list.data?.super_admins ?? []
  const taken = new Set(rows.map((row) => row.user_id).filter(Boolean))

  const reload = async () => {
    await queryClient.invalidateQueries({ queryKey: SUPER_ADMINS_KEY })
    await refresh()
  }

  const add = async (person: PersonOption | null) => {
    if (!person) return
    setBusy(true)
    try {
      await client.addSuperAdmin(person.email)
      await reload()
      toast.success(`${person.email} is now a super admin`)
    } catch (error) {
      toast.error(`Could not make ${person.email} a super admin: ${errorText(error)}`)
    } finally {
      setBusy(false)
    }
  }

  const remove = async () => {
    if (!removing?.user_id) return
    setBusy(true)
    try {
      await client.removeSuperAdmin(removing.user_id)
      await reload()
      toast.success(`${removing.name || removing.email} is no longer a super admin`)
      setRemoving(null)
    } catch (error) {
      toast.error(`Could not remove ${removing.name || removing.email}: ${errorText(error)}`)
    } finally {
      setBusy(false)
    }
  }

  const columns: Column<SuperAdmin>[] = [
    {
      id: 'person',
      header: 'Person',
      col: { width: '60%' },
      cell: (row) => (
        <ResourceName
          title={row.name || row.email}
          meta={row.user_id ? (row.name ? row.email : undefined) : 'No account yet'}
        />
      ),
    },
    {
      id: 'how',
      header: 'How they are one',
      cell: (row) => <Badge color="gray-inverse">{howText(row)}</Badge>,
    },
  ]

  return (
    <>
      <Note tone="neutral">
        Super admins decide who is a content admin or a super admin and who holds transcript access,
        audit log access or full data access. Addresses listed in instance.yaml are removed there,
        not here.
      </Note>
      <PersonPicker
        id="add-super-admin"
        aria-label="Make someone a super admin"
        placeholder="Add a super admin by name or email"
        source="active-users"
        search={search}
        disabled={busy}
        taken={(p) => (taken.has(p.id) ? 'Already a super admin' : null)}
        nobodyMatches="No account matches. A super admin needs an account first."
        onChange={(person) => void add(person)}
      />
      {list.isError ? (
        <StateView
          state="failed"
          message={`Could not load the super admins: ${errorText(list.error)}`}
        />
      ) : (
        <IndexBody<SuperAdmin>
          columns={columns}
          rows={rows}
          rowKey={(row) => row.user_id ?? row.email}
          tableExtraClassName="data-table--stack"
          state={list.isPending ? 'loading' : rows.length === 0 ? 'empty' : 'ready'}
          messages={{ loading: 'Loading super admins', empty: 'Nobody yet. Add people above.' }}
          rowActions={{
            label: (row) => `Actions for ${row.name || row.email}`,
            menu: (row) =>
              row.listed || !row.user_id
                ? []
                : [
                    {
                      label: 'Remove super admin',
                      danger: true,
                      onSelect: () => setRemoving(row),
                    },
                  ],
          }}
        />
      )}
      <ConfirmAction
        open={removing !== null}
        title={removing ? `Remove ${removing.name || removing.email} as a super admin?` : ''}
        body="They can no longer change who is an admin or a super admin, grant the internal-data rights or change server configuration."
        confirmLabel="Remove"
        busyLabel="Removing…"
        busy={busy}
        onCancel={() => setRemoving(null)}
        onConfirm={() => void remove()}
      />
    </>
  )
}
