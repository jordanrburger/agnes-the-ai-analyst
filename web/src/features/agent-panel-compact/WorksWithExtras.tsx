import { ButtonInline } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { AppLink, ConfirmAction, ListRow, OverflowMenu } from '../../patterns'
import { autonomyApi } from '../agent-settings/autonomyApi'
import type { Credential } from '../agent-settings/autonomyModel'
import { personalAgentSettingsHref } from '../chat/agentPage'

const repos = (credential: Credential): string => {
  const config = credential.config
  const list =
    config && typeof config === 'object' && Array.isArray(Reflect.get(config, 'repositories'))
      ? (Reflect.get(config, 'repositories') as unknown[]).filter(
          (r): r is string => typeof r === 'string',
        )
      : []
  return list.length ? list.join(', ') : 'Every repository the token can reach'
}

export function WorksWithExtras({
  api,
  agentId,
  personal,
  manage,
}: {
  api: ApiClient
  agentId: string
  personal: boolean
  manage: boolean
}) {
  const client = useMemo(() => autonomyApi(api), [api])
  const queryClient = useQueryClient()
  const key = ['agent-panel', 'credentials', agentId] as const
  const credentials = useQuery({
    queryKey: key,
    queryFn: () => client.credentials(agentId),
    enabled: manage,
    retry: false,
  })
  const [removing, setRemoving] = useState<Credential | null>(null)
  const remove = useMutation({
    mutationFn: (credential: Credential) =>
      client.removeCredential(agentId, credential.kind, credential.ref),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: key }),
    meta: { success: 'Git access removed.' },
  })
  const git = (credentials.data ?? []).filter((c) => c.kind === 'git')
  if (!personal && git.length === 0) return null
  return (
    <div className="agent-panel-compact__extras">
      {git.map((credential) => (
        <ListRow
          key={`${credential.kind}:${credential.ref}`}
          interactive={false}
          title={`Git · ${credential.ref}`}
          sub={repos(credential)}
          action={
            <OverflowMenu
              label={`More for Git access to ${credential.ref}`}
              items={[{ label: 'Remove…', danger: true, onSelect: () => setRemoving(credential) }]}
            />
          }
        />
      ))}
      {personal ? (
        <ListRow
          interactive={false}
          title="Artifacts it watches"
          sub="The artifacts you follow, with a daily digest of what changed."
          action={
            <ButtonInline color="link" asChild>
              <AppLink href={personalAgentSettingsHref(agentId)}>Manage</AppLink>
            </ButtonInline>
          }
        />
      ) : null}
      <ConfirmAction
        open={removing !== null}
        title={`Remove Git access to ${removing?.ref ?? ''}?`}
        body="The agent falls back to your own access. Ask it in the chat to add a token again."
        confirmLabel="Remove"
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
