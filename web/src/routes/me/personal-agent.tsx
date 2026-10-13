import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo } from 'react'
import { agentKeys, personalAgentApi } from '../../features/personal-agent/api'
import { failureText } from '../../features/personal-agent/format'
import { agentHeader, agentNotes, agentSections } from '../../features/personal-agent/sections'
import { DetailPage } from '../../patterns'
import { useFormSections, type FormValues } from '../../patterns/FormPage'
import { toast } from '../../patterns/toast'

export const Route = createFileRoute('/me/personal-agent')({
  component: PersonalAgentRoute,
})

function PersonalAgentRoute() {
  const { api: client, bootstrap } = Route.useRouteContext()
  const api = useMemo(() => personalAgentApi(client), [client])
  const queryClient = useQueryClient()
  const form = useFormSections()
  const status = useQuery({ queryKey: agentKeys.status, queryFn: api.status })
  const settings = useQuery({ queryKey: agentKeys.settings, queryFn: api.settings })
  const digests = useQuery({ queryKey: agentKeys.digests, queryFn: api.digests })

  useEffect(() => {
    document.title = `Your artifact agent — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  const refresh = () => queryClient.invalidateQueries({ queryKey: agentKeys.status })
  const pause = useMutation({
    mutationFn: (paused: boolean) => api.update({ paused }),
    onSuccess: refresh,
    onError: (e) => toast.error(failureText(e)),
  })
  const report = useMutation({
    mutationFn: (eventId: string) => api.reportMissed(eventId),
    onSuccess: () => {
      toast.success('Reported. Your agent keeps a count of changes you wanted to hear about.')
      return queryClient.invalidateQueries({ queryKey: agentKeys.digests })
    },
    onError: (e) => toast.error(failureText(e)),
  })
  const saveSettings = async (values: FormValues) => {
    await api.update({
      auto_follow: values.auto_follow === true,
      digest_local_time: String(values.digest_local_time ?? ''),
      timezone: String(values.timezone ?? ''),
    })
    await queryClient.invalidateQueries({ queryKey: agentKeys.settings })
  }

  return (
    <DetailPage
      query={status}
      loading="Loading your artifact agent…"
      failed="Your artifact agent could not be loaded. Reload to try again."
      notFound="Your artifact agent could not be found."
      header={(data) =>
        agentHeader(data, pause.isPending, () => pause.mutate(data.pause_reason !== 'user'))
      }
      notes={agentNotes}
      sections={(data) =>
        agentSections({
          status: data,
          settings: settings.data,
          digests: digests.data,
          form,
          reporting: report.isPending ? (report.variables ?? null) : null,
          onSaveSettings: saveSettings,
          onReport: (eventId) => report.mutate(eventId),
        })
      }
    >
      {form.guard}
    </DetailPage>
  )
}
