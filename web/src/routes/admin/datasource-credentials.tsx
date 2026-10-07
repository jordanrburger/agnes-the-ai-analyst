import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useMemo } from 'react'
import { ToastStack, useToasts } from '../../components/Toaster'
import { datasourceCredentialsApi } from '../../features/datasource-credentials/api'
import {
  bigQuerySection,
  clearActions,
  gwsSection,
  type SectionDeps,
} from '../../features/datasource-credentials/sections'
import { Note, StateView } from '../../patterns'
import { FormPage } from '../../patterns/FormPage'

const SUBTITLE =
  'Store instance-level secrets in the server vault. Environment variables always take precedence. Stored values are encrypted and never echoed back.'

const QUERY_KEY = ['datasource-secrets'] as const

export const Route = createFileRoute('/admin/datasource-credentials')({
  component: DatasourceCredentialsRoute,
})

function VaultKeyMissing() {
  return (
    <Note tone="warn">
      <strong>Vault key not configured</strong> — set <code>AGNES_VAULT_KEY</code> on the server to
      store credentials here. Generate one with{' '}
      <code>
        python -c &quot;from cryptography.fernet import Fernet;
        print(Fernet.generate_key().decode())&quot;
      </code>{' '}
      and add <code>AGNES_VAULT_KEY=&lt;value&gt;</code> to the server environment.
    </Note>
  )
}

function DatasourceCredentialsRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => datasourceCredentialsApi(api), [api])
  const queryClient = useQueryClient()
  const { toasts, toast } = useToasts()
  const status = useQuery({ queryKey: QUERY_KEY, queryFn: client.status })

  const deps: SectionDeps = {
    client,
    brand: bootstrap.instance.brand || 'Agnes',
    saved: async (message) => {
      await queryClient.invalidateQueries({ queryKey: QUERY_KEY })
      toast(message, 'success')
    },
  }

  return (
    <FormPage
      query={status}
      header={() => ({ eyebrow: 'Secrets', title: 'Instance secrets', subtitle: SUBTITLE })}
      notes={(s) => (
        <>
          {!s.vault_key_configured && <VaultKeyMissing />}
          <Note
            tone="neutral"
            action={{ label: 'Data sources', href: '/admin/data-sources', variant: 'secondary' }}
          >
            Keboola projects moved — connect, browse and register tables at Data sources.
          </Note>
        </>
      )}
      sections={(s) => [gwsSection(s, deps), bigQuerySection(s, deps)]}
      danger={(s) => clearActions(s, deps)}
      loading={<StateView state="loading" message="Loading secrets…" />}
      failed={<StateView state="failed" message="Failed to load secrets" />}
    >
      <ToastStack toasts={toasts} />
    </FormPage>
  )
}
