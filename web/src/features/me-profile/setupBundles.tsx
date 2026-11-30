import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { ApiError } from '../../api/errors'
import { ConfirmAction, IndexSection, Timestamp } from '../../patterns'
import { toast } from '../../patterns/toast'
import { profileKeys, type MeProfileApi, type SetupTokenItem } from './api'

const bundlePrefix = (id: string) => id.replaceAll('-', '').slice(0, 8)

export function SetupBundlesBody({ api }: { api: MeProfileApi }) {
  const queryClient = useQueryClient()
  const bundles = useQuery({ queryKey: profileKeys.setupTokens, queryFn: api.setupTokens })
  const [pending, setPending] = useState<string | null>(null)
  const revoke = useMutation({
    mutationFn: api.revokeSetupToken,
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: profileKeys.setupTokens }),
        queryClient.invalidateQueries({ queryKey: profileKeys.tokens }),
      ])
      setPending(null)
      toast.success('Cowork setup bundle revoked')
    },
    onError: async (error) => {
      if (!(error instanceof ApiError) || error.status !== 404) return
      setPending(null)
      toast.error('This Cowork setup bundle is no longer available to revoke.')
      await queryClient.invalidateQueries({ queryKey: profileKeys.setupTokens })
    },
  })

  return (
    <>
      <IndexSection<SetupTokenItem>
        title="Cowork setup bundles"
        headless
        query={bundles}
        body={{
          rowKey: (bundle) => bundle.id,
          columns: [
            {
              id: 'prefix',
              header: 'Bundle prefix',
              cell: (bundle) => <code>{bundlePrefix(bundle.id)}</code>,
            },
            {
              id: 'created',
              header: 'Created',
              cell: (bundle) => <Timestamp value={bundle.created_at} />,
            },
            {
              id: 'expires',
              header: 'Expires',
              cell: (bundle) => <Timestamp value={bundle.expires_at} />,
            },
          ],
          rowActions: {
            label: (bundle) => `Actions for Cowork setup bundle ${bundlePrefix(bundle.id)}`,
            menu: (bundle) => [
              {
                label: 'Revoke',
                danger: true,
                onSelect: () => {
                  revoke.reset()
                  setPending(bundle.id)
                },
              },
            ],
          },
          messages: {
            loading: 'Loading Cowork setup bundles…',
            empty: 'No Cowork setup bundles are waiting to be exchanged.',
            failed: 'Could not load Cowork setup bundles.',
          },
          onRetry: () => void bundles.refetch(),
        }}
      />
      <ConfirmAction
        open={pending !== null}
        title={
          pending
            ? `Revoke Cowork setup bundle ${bundlePrefix(pending)}?`
            : 'Revoke Cowork setup bundle?'
        }
        body="This blocks future exchanges and revokes the access token included in the bundle."
        confirmLabel="Revoke bundle"
        busyLabel="Revoking…"
        busy={revoke.isPending}
        error={revoke.isError ? 'Could not revoke the Cowork setup bundle. Try again.' : undefined}
        tone="danger"
        onCancel={() => {
          if (!revoke.isPending) setPending(null)
        }}
        onConfirm={() => pending && revoke.mutate(pending)}
      />
    </>
  )
}
