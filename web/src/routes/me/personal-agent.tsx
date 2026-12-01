import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo } from 'react'
import { agentKeys, personalAgentApi } from '../../features/personal-agent/api'
import { failureText, settingsChanges } from '../../features/personal-agent/format'
import { agentHeader, agentNotes, agentSections } from '../../features/personal-agent/sections'
import { StandingInstructions } from '../../features/personal-agent/StandingInstructions'
import { standingApi } from '../../features/personal-agent/standing'
import { DetailPage } from '../../patterns'
import { useFormSections, type FormValues } from '../../patterns/FormPage'
import { toast } from '../../patterns/toast'
import { useValidatedSearch } from '../../useValidatedSearch'

export const Route = createFileRoute('/me/personal-agent')({
  validateSearch: (raw: Record<string, unknown>): { digest?: string; from?: string } => ({
    ...(typeof raw.digest === 'string' && raw.digest ? { digest: raw.digest } : {}),
    ...(typeof raw.from === 'string' && raw.from ? { from: raw.from } : {}),
  }),
  component: PersonalAgentRoute,
})

function PersonalAgentRoute() {
  const { api: client, bootstrap } = Route.useRouteContext()
  const api = useMemo(() => personalAgentApi(client), [client])
  const standing = useMemo(() => standingApi(client), [client])
  const queryClient = useQueryClient()
  const { digest: digestId, from } = useValidatedSearch(Route)
  const form = useFormSections()
  const status = useQuery({ queryKey: agentKeys.status, queryFn: api.status })
  const settings = useQuery({ queryKey: agentKeys.settings, queryFn: api.settings })
  const digests = useQuery({ queryKey: agentKeys.digests, queryFn: api.digests })

  const opened = useQuery({
    queryKey: [...agentKeys.digests, digestId],
    queryFn: () => api.digest(digestId ?? ''),
    enabled: digestId !== undefined,
  })

  useEffect(() => {
    document.title = `Your artifact agent — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  const refresh = () => queryClient.invalidateQueries({ queryKey: agentKeys.status })
  const pause = useMutation({
    meta: { success: { inPlace: true } },
    mutationFn: (paused: boolean) => api.update({ paused }),
    onSuccess: refresh,
    onError: (e) => toast.error(failureText(e)),
  })
  const report = useMutation({
    mutationFn: (eventId: string) => api.reportMissed(eventId),
    onSuccess: () => {
      toast.success('Reported. Your agent keeps a count of changes you wanted to hear about.')
      return Promise.all([
        queryClient.invalidateQueries({ queryKey: agentKeys.digests }),
        queryClient.invalidateQueries({ queryKey: agentKeys.status }),
      ])
    },
    onError: (e) => toast.error(failureText(e)),
  })
  const decide = useMutation({
    mutationFn: ({ ruleId, confirm }: { ruleId: string; confirm: boolean }) =>
      confirm ? api.confirmRule(ruleId) : api.rejectRule(ruleId),
    onSuccess: (_data, { confirm }) => {
      toast.success(confirm ? 'Change confirmed.' : 'Proposal rejected.')
      return Promise.all([
        queryClient.invalidateQueries({ queryKey: agentKeys.status }),
        queryClient.invalidateQueries({ queryKey: agentKeys.rules }),
      ])
    },
    onError: (e) => toast.error(failureText(e)),
  })
  const saveSettings = async (values: FormValues) => {
    const changes = settings.data ? settingsChanges(settings.data, values) : {}
    if (Object.keys(changes).length > 0) await api.update(changes)
    await queryClient.invalidateQueries({ queryKey: agentKeys.settings })
  }

  return (
    <DetailPage
      wide
      query={status}
      loading="Loading your artifact agent…"
      failed="Your artifact agent could not be loaded. Reload to try again."
      notFound="Your artifact agent could not be found."
      header={(data) =>
        agentHeader(
          data,
          pause.isPending,
          () => pause.mutate(data.pause_reason !== 'user'),
          bootstrap.agent_conversations && data.provisioned ? (data.agent_id ?? null) : null,
          from
            ? { href: `/agents?open=${encodeURIComponent(from)}`, label: 'Back to the chat' }
            : undefined,
        )
      }
      notes={agentNotes}
      sections={(data) =>
        agentSections({
          status: data,
          settings: settings.data,
          digests,
          opened: opened.data,
          form,
          reporting: report.isPending ? (report.variables ?? null) : null,
          deciding: decide.isPending ? (decide.variables?.ruleId ?? null) : null,
          onSaveSettings: saveSettings,
          onReport: (eventId) => report.mutate(eventId),
          onConfirmRule: (ruleId) => decide.mutate({ ruleId, confirm: true }),
          onRejectRule: (ruleId) => decide.mutate({ ruleId, confirm: false }),
          standing: bootstrap.standing_instructions ? (
            <StandingInstructions api={standing} agentId={data.agent_id ?? null} />
          ) : undefined,
        })
      }
    >
      {form.guard}
    </DetailPage>
  )
}
