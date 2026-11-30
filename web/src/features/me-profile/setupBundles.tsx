import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { ApiError } from '../../api/errors'
import { ConfirmAction, IndexBody, ResourceName, StateView, Timestamp } from '../../patterns'
import { toast } from '../../patterns/toast'
import { profileKeys, type MeProfileApi, type SetupTokenItem } from './api'

const bundlePrefix = (id: string) => id.replaceAll('-', '').slice(0, 8)
const issuedTokenHint = 'Check Personal access tokens for any token issued during setup.'

export function SetupBundlesBody({ api }: { api: MeProfileApi }) {
  const queryClient = useQueryClient()
  const bundles = useQuery({ queryKey: profileKeys.setupTokens, queryFn: api.setupTokens })
  const [pending, setPending] = useState<string | null>(null)
  const state = bundles.isPending ? 'loading' : bundles.isError ? 'failed' : 'ready'
  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: profileKeys.setupTokens }),
      queryClient.invalidateQueries({ queryKey: profileKeys.tokens }),
    ])
  const revoke = useMutation({
    mutationFn: api.revokeSetupToken,
    onSuccess: () => {
      setPending(null)
      toast.success(`Cowork setup bundle revoked. ${issuedTokenHint}`)
      void refresh()
    },
    onError: (error) => {
      if (!(error instanceof ApiError) || error.status !== 404) return
      setPending(null)
      toast.error(`This Cowork setup bundle is no longer available to revoke. ${issuedTokenHint}`)
      void refresh()
    },
  })

  return (
    <>
      {state === 'ready' && bundles.data?.length === 0 ? (
        <StateView
          state="empty"
          message={`No Cowork setup bundles are waiting to be exchanged. ${issuedTokenHint}`}
        />
      ) : (
        <IndexBody<SetupTokenItem>
          rows={bundles.data}
          state={state}
          rowKey={(bundle) => bundle.id}
          columns={[
            {
              id: 'prefix',
              header: 'Bundle',
              cell: (bundle) => (
                <ResourceName
                  title={`${bundlePrefix(bundle.id)}…`}
                  meta={
                    <span className="tw:whitespace-normal">
                      Created <Timestamp value={bundle.created_at} />
                    </span>
                  }
                  metaLines={2}
                />
              ),
            },
            {
              id: 'expires',
              header: 'Expires',
              cell: (bundle) => <Timestamp value={bundle.expires_at} />,
            },
          ]}
          rowActions={{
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
          }}
          messages={{
            loading: 'Loading Cowork setup bundles…',
            empty: '',
            failed: 'Could not load Cowork setup bundles.',
          }}
          onRetry={() => void bundles.refetch()}
        />
      )}
      <ConfirmAction
        open={pending !== null}
        title={
          pending
            ? `Revoke Cowork setup bundle ${bundlePrefix(pending)}?`
            : 'Revoke Cowork setup bundle?'
        }
        body="This blocks future exchanges and revokes the access token included in the bundle. If this bundle was already exchanged, check Personal access tokens for the token issued during setup."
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
