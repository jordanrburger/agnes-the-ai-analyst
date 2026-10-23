import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ConfirmAction } from '../../patterns/ConfirmAction'
import { dateTime } from '../../patterns/moment'
import { toast } from '../../patterns/toast'
import { editorApi, KEYS, readableError, type WorkingCopySummary } from './api'

const VISIBLE = 5

export const editorPath = (id: string) => `/artifacts/edit/${encodeURIComponent(id)}`

export async function startWriting(client: ApiClient): Promise<void> {
  try {
    const created = await editorApi(client).create({ mode: 'document' })
    window.location.assign(editorPath(created.id))
  } catch (error) {
    toast.error(readableError(error, 'Could not start a new document'))
  }
}

export function WorkingCopiesSection({ client }: { client: ApiClient }) {
  const api = useMemo(() => editorApi(client), [client])
  const queryClient = useQueryClient()
  const [asking, setAsking] = useState<WorkingCopySummary | null>(null)
  const [showAll, setShowAll] = useState(false)
  const list = useQuery({ queryKey: KEYS.mine, queryFn: api.mine, retry: false })
  const remove = useMutation({
    mutationFn: (id: string) => api.remove(id),
    onSuccess: () => {
      setAsking(null)
      void queryClient.invalidateQueries({ queryKey: KEYS.mine })
    },
    meta: { errorShownInline: true },
  })
  const rows = list.data?.data ?? []
  if (rows.length === 0) return null
  const shown = showAll ? rows : rows.slice(0, VISIBLE)
  return (
    <section
      aria-labelledby="working-copies-heading"
      style={{
        margin: '0 0 16px',
        padding: '12px 16px',
        borderRadius: 'var(--ds-radius-md)',
        background: 'var(--ds-surface-sunken)',
      }}
    >
      <h2 id="working-copies-heading" style={{ margin: 0, fontSize: 15, fontWeight: 600 }}>
        My working copies
      </h2>
      <p style={{ margin: '2px 0 8px', fontSize: 13, color: 'var(--ds-text-muted)' }}>
        Only you can see these. They are not published until you publish them.
      </p>
      <ul style={{ listStyle: 'none', margin: 0, padding: 0, display: 'grid', gap: 4 }}>
        {shown.map((row) => (
          <li
            key={row.id}
            style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}
          >
            <span style={{ flex: '1 1 200px', minWidth: 0 }}>
              <strong style={{ fontWeight: 500 }}>{row.title || 'Untitled document'}</strong>
              <span style={{ marginLeft: 8, fontSize: 13, color: 'var(--ds-text-muted)' }}>
                {row.artifact_id ? 'Edit of a published artifact' : 'New document'} · saved{' '}
                {dateTime(row.updated_at)}
              </span>
            </span>
            <Button
              type="button"
              variant="secondary"
              size="small"
              onClick={() => window.location.assign(editorPath(row.id))}
            >
              Open
            </Button>
            <Button type="button" variant="invisible" size="small" onClick={() => setAsking(row)}>
              Discard
            </Button>
          </li>
        ))}
      </ul>
      {rows.length > VISIBLE && (
        <Button
          type="button"
          variant="invisible"
          size="small"
          onClick={() => setShowAll((all) => !all)}
        >
          {showAll ? 'Show fewer' : `Show all ${rows.length}`}
        </Button>
      )}
      <ConfirmAction
        open={asking !== null}
        title="Discard this working copy?"
        body="Your unpublished text is deleted. Published versions are not affected."
        confirmLabel="Discard"
        busyLabel="Discarding…"
        busy={remove.isPending}
        error={remove.isError ? readableError(remove.error, 'Could not discard it') : undefined}
        onCancel={() => setAsking(null)}
        onConfirm={() => asking && remove.mutate(asking.id)}
      />
    </section>
  )
}
