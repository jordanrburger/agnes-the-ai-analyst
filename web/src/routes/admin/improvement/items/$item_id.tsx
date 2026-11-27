import { createFileRoute } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { toast } from '../../../../patterns/toast'
import { ConfirmAction, DetailPage, StateView } from '../../../../patterns'
import { autopilotOn } from '../../../../features/improvement/autopilot'
import { improvementApi } from '../../../../features/improvement/api'
import {
  itemAside,
  itemHeader,
  itemNotes,
  itemSections,
} from '../../../../features/improvement/item-sections'
import { NoteField } from '../../../../features/improvement/NoteField'
import { RetireOpenProposals } from '../../../../features/improvement/RetireOpenProposals'
import { humanError } from '../../../../api/errorMessages'

export const Route = createFileRoute('/admin/improvement/items/$item_id')({
  component: ItemRoute,
})

function ItemRoute() {
  const { item_id } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => improvementApi(api), [api])
  const queryClient = useQueryClient()
  const [retiring, setRetiring] = useState(false)
  const [note, setNote] = useState('')

  const item = useQuery({
    queryKey: ['improvement', 'item', item_id],
    queryFn: () => client.item(item_id),
  })
  const originId = item.data?.proposal_id ?? null
  const origin = useQuery({
    queryKey: ['improvement', 'proposal', originId],
    queryFn: () => client.proposal(originId ?? ''),
    enabled: originId !== null && autopilotOn(bootstrap),
  })
  const usage = useQuery({
    queryKey: ['improvement', 'item-usage', item_id],
    queryFn: () => client.itemUsage(item_id),
  })
  const domains = useQuery({ queryKey: ['improvement', 'domains'], queryFn: client.domains })

  const retire = useMutation({
    mutationFn: () => client.retire(item_id, note.trim() || null),
    onSuccess: () => {
      setRetiring(false)
      setNote('')
      toast('Retired. It is no longer delivered.', 'success')
      return queryClient.invalidateQueries({ queryKey: ['improvement'] })
    },
    onError: (e: Error) => toast('Could not retire it: ' + humanError(e), 'error'),
  })

  return (
    <DetailPage
      query={item}
      header={(i) => itemHeader(i, () => setRetiring(true))}
      notes={itemNotes}
      sections={(i) => itemSections(i, { client, usage, isAdmin: bootstrap.user.is_admin })}
      aside={(i) =>
        itemAside(i, domains.data ?? [], { proposal: origin.data, failed: origin.isError })
      }
      loading="Loading memory item"
      failed={<StateView state="failed" message="Failed to load this memory item." />}
      notFound={<StateView state="not_found" message="This memory item does not exist." />}
    >
      <ConfirmAction
        open={retiring}
        title="Retire this memory item?"
        body="It stops being delivered to anyone. Its history, evidence and checks stay."
        confirmLabel="Retire"
        busyLabel="Retiring…"
        busy={retire.isPending}
        tone="danger"
        onCancel={() => setRetiring(false)}
        onConfirm={() => retire.mutate()}
      >
        <RetireOpenProposals proposals={item.data?.open_proposals ?? []} />
        <NoteField id="imp-retire-note" label="Note (optional)" value={note} onChange={setNote} />
      </ConfirmAction>
    </DetailPage>
  )
}
