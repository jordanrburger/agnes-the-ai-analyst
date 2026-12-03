import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Fragment, useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ConfirmAction, CopyValue, ListRow, OverflowMenu, relativeAgo } from '../../patterns'
import { autonomyApi } from '../agent-settings/autonomyApi'
import type { Trigger } from '../agent-settings/autonomyModel'

const firedLine = (trigger: Trigger) =>
  trigger.last_fired_at ? `Last started ${relativeAgo(trigger.last_fired_at)}` : 'Not started yet'

export function TriggersBlock({
  api,
  slug,
  manage,
}: {
  api: ApiClient
  slug: string
  manage: boolean
}) {
  const client = useMemo(() => autonomyApi(api), [api])
  const queryClient = useQueryClient()
  const key = ['agent-panel', 'triggers', slug] as const
  const triggers = useQuery({
    queryKey: key,
    queryFn: () => client.triggers(slug),
    enabled: Boolean(slug),
    retry: false,
  })
  const [removing, setRemoving] = useState<Trigger | null>(null)
  const toggle = useMutation({
    mutationFn: (trigger: Trigger) => client.setTriggerEnabled(slug, trigger.id, !trigger.enabled),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: key }),
    meta: {
      success: (saved: unknown) =>
        (saved as Trigger).enabled ? 'Trigger turned on.' : 'Trigger paused.',
    },
  })
  const remove = useMutation({
    mutationFn: (trigger: Trigger) => client.deleteTrigger(slug, trigger.id),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: key }),
    meta: { success: 'Trigger deleted.' },
  })
  const rows = triggers.data ?? []
  if (rows.length === 0) return null
  return (
    <div className="agent-panel-compact__triggers" aria-label="Triggers">
      {rows.map((trigger) => (
        <Fragment key={trigger.id}>
          <ListRow
            interactive={false}
            title={trigger.name}
            sub={`When ${trigger.verifier === 'none' ? 'a request' : trigger.verifier} sends an event · ${firedLine(trigger)}${trigger.enabled ? '' : ' · Paused'}`}
            muted={!trigger.enabled}
            action={
              manage ? (
                <OverflowMenu
                  label={`More for ${trigger.name}`}
                  items={[
                    {
                      label: trigger.enabled ? 'Pause' : 'Turn on',
                      onSelect: () => toggle.mutate(trigger),
                    },
                    { label: 'Delete…', danger: true, onSelect: () => setRemoving(trigger) },
                  ]}
                />
              ) : undefined
            }
          />
          {manage ? (
            <CopyValue
              label={`Address of ${trigger.name}`}
              value={trigger.fire_url}
              copiedLabel="Copied"
            />
          ) : null}
        </Fragment>
      ))}
      <ConfirmAction
        open={removing !== null}
        title={`Delete “${removing?.name ?? ''}”?`}
        body="The system that sends to it gets an error from now on. This cannot be undone."
        confirmLabel="Delete"
        busy={remove.isPending}
        onCancel={() => setRemoving(null)}
        onConfirm={() => {
          if (removing) remove.mutate(removing)
          setRemoving(null)
        }}
      />
    </div>
  )
}
