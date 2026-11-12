import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useMemo } from 'react'
import { Note, StateView, type NoteItem } from '../../../../patterns'
import { FormPage } from '../../../../patterns/FormPage'
import { toast } from '../../../../patterns/toast'
import { fleaEditApi, type FleaEdit } from '../../../../features/flea-edit/api'
import { editError, editFields, editValues, toSave } from '../../../../features/flea-edit/model'
import { blockedEntity } from '../../../../features/store-upload/model'

export const Route = createFileRoute('/marketplace/flea/$entity_id/edit')({
  remountDeps: ({ params }) => params.entity_id,
  component: FleaEditRoute,
})

function noteItems(entity: FleaEdit): NoteItem[] {
  const items: NoteItem[] = []
  if (entity.pending)
    items.push({
      id: 'pending',
      tone: 'warn',
      title: 'A previous edit is still under review',
      detail: `Submission ${entity.pending.id.slice(0, 8)} is being checked (${entity.pending.status}). Edits are temporarily disabled until the verdict lands. The detail page auto-refreshes when it does.`,
    })
  entity.lint_findings.forEach((finding, index) =>
    items.push({
      id: `lint-${index}`,
      tone: 'neutral',
      title: finding.message,
      detail: `Advisory ${finding.severity} from the skill linter. It never blocks publication; addressing it improves discoverability.`,
      action: finding.doc_url ? { label: 'Guideline', href: finding.doc_url } : undefined,
    }),
  )
  return items
}

function FleaEditRoute() {
  const { entity_id } = Route.useParams()
  const navigate = Route.useNavigate()
  const { api } = Route.useRouteContext()
  const client = useMemo(() => fleaEditApi(api), [api])
  const queryClient = useQueryClient()
  const queryKey = ['flea-edit', entity_id]
  const query = useQuery({ queryKey, queryFn: () => client.get(entity_id) })
  const detail = `/marketplace/flea/${entity_id}`

  const save = async (entity: FleaEdit, values: Parameters<typeof toSave>[1]) => {
    try {
      await client.save(entity_id, toSave(entity, values))
    } catch (error) {
      const blocked = blockedEntity(error)
      if (blocked) {
        await navigate({
          to: '/marketplace/flea/$entity_id',
          params: { entity_id: blocked },
          ignoreBlocker: true,
        })
        return
      }
      throw new Error(editError(error), { cause: error })
    }
    await queryClient.invalidateQueries({ queryKey: ['marketplace-detail'] })
    await queryClient.invalidateQueries({ queryKey })
    toast('Saved', 'success')
    await navigate({
      to: '/marketplace/flea/$entity_id',
      params: { entity_id },
      ignoreBlocker: true,
    })
  }

  return (
    <FormPage
      query={query}
      header={(entity) => ({
        title: `Edit · ${entity.type} · ${entity.name}`,
        back: { href: detail, label: entity.title || entity.name },
      })}
      notes={(entity) => {
        const items = noteItems(entity)
        return items.length > 0 ? <Note items={items} /> : null
      }}
      sections={(entity) => [
        {
          id: 'listing',
          title: 'Listing',
          fields: editFields(entity),
          values: editValues(entity),
          revision: `${entity.version_no}:${entity.version}`,
          submitDisabled: entity.pending !== null && entity.pending !== undefined,
          onSubmit: (values) => save(entity, values),
        },
      ]}
      loading="Loading item…"
      failed={<StateView state="failed" message="Failed to load the item" />}
    />
  )
}
