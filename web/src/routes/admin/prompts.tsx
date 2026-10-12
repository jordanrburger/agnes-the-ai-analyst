import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import { ToastStack, useToasts } from '../../components/Toaster'
import { PROMPT_KINDS, promptsApi } from '../../features/admin-prompts/api'
import {
  promptSection,
  resetActions,
  type SectionDeps,
} from '../../features/admin-prompts/sections'
import { CodeBlock, ResultDialog, StateView } from '../../patterns'
import { FormPage } from '../../patterns/FormPage'

const SUBTITLE =
  'The prompts every analyst workspace is seeded with, and the Git repo they can bind to. Edit inline (Editor override) or point a prompt at a file in the template repo (Git).'

const QUERY_KEY = ['admin-prompts'] as const

export const Route = createFileRoute('/admin/prompts')({
  component: AdminPromptsRoute,
})

interface Preview {
  title: string
  content: string
}

function AdminPromptsRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => promptsApi(api), [api])
  const queryClient = useQueryClient()
  const { toasts, toast } = useToasts()
  const [preview, setPreview] = useState<Preview | null>(null)
  const prompts = useQuery({ queryKey: QUERY_KEY, queryFn: client.load })

  const deps: SectionDeps = {
    client,
    saved: async (message) => {
      await queryClient.invalidateQueries({ queryKey: QUERY_KEY })
      toast(message, 'success')
    },
    failed: (message) => toast(message, 'error'),
    showPreview: (title, content) => setPreview({ title, content }),
  }

  return (
    <FormPage
      query={prompts}
      header={() => ({ eyebrow: 'Agent experience', title: 'Prompts', subtitle: SUBTITLE })}
      sections={(data) => PROMPT_KINDS.map((kind) => promptSection(kind, data, deps))}
      danger={(data) => resetActions(data, deps)}
      loading="Loading prompts…"
      failed={<StateView state="failed" message="Failed to load prompts" />}
    >
      {preview && (
        <ResultDialog title={preview.title} onClose={() => setPreview(null)}>
          <CodeBlock code={preview.content} label={preview.title} />
        </ResultDialog>
      )}
      <ToastStack toasts={toasts} />
    </FormPage>
  )
}
