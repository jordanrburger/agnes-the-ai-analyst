import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useMemo } from 'react'
import { ToastStack, useToasts } from '../../components/Toaster'
import { memoryMiningApi, type ConsentState } from '../../features/memory-mining/api'
import { StateView } from '../../patterns'
import { FormPage, type FormSection } from '../../patterns/FormPage'

const SUBTITLE =
  'Whether reusable knowledge may be distilled from your past session transcripts into shared corporate memory.'

const CONSENT_HELP =
  'When you opt in, an admin may distill reusable knowledge from your past session transcripts ' +
  'into shared corporate memory that other analysts can see. Every distilled item is PII-scanned, ' +
  'carries provenance back to you, and is reviewed by an admin before it goes live. This is off ' +
  'by default and you can change it any time.'

const QUERY_KEY = ['memory-mining-consent'] as const

export const Route = createFileRoute('/me/memory-mining')({
  component: MemoryMiningRoute,
})

function MemoryMiningRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => memoryMiningApi(api), [api])
  const queryClient = useQueryClient()
  const { toasts, toast } = useToasts()
  const consent = useQuery({ queryKey: QUERY_KEY, queryFn: client.consent })

  const consentSection = (state: ConsentState): FormSection => ({
    id: 'consent',
    title: 'Consent',
    fields: [
      { kind: 'toggle', name: 'opted_in', label: 'Allow memory mining', help: CONSENT_HELP },
    ],
    values: { opted_in: state.opted_in },
    onSubmit: async (values) => {
      const next = await client.setConsent(values.opted_in === true)
      queryClient.setQueryData(QUERY_KEY, next)
      toast(next.opted_in ? 'Opted in to memory mining' : 'Opted out of memory mining', 'success')
    },
  })

  return (
    <FormPage
      query={consent}
      header={() => ({ title: 'Memory mining', subtitle: SUBTITLE })}
      sections={(state) => [consentSection(state)]}
      loading={<StateView state="loading" message="Loading consent…" />}
      failed={<StateView state="failed" message="Failed to load consent" />}
    >
      <ToastStack toasts={toasts} />
    </FormPage>
  )
}
