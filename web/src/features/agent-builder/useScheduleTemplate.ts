import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { toast } from '../../patterns/toast'
import type { BuilderAgent, PageContext } from './model'
import { builderSchedulesApi, scheduleErrorMessage, templateSchedule } from './schedules'

export function useScheduleTemplate(
  api: ApiClient,
  context: PageContext | undefined,
  isNew: boolean,
) {
  const [keep, setKeep] = useState(true)
  const fields = context?.template_prefill?.fields
  const suggestion = useMemo(
    () => (isNew ? templateSchedule(fields?.suggested_schedule, fields?.name, new Date()) : null),
    [fields, isNew],
  )

  const onCreated = async (created: BuilderAgent) => {
    if (!suggestion || !keep || !created.slug) return
    await builderSchedulesApi(api)
      .create(created.slug, {
        name: suggestion.name,
        schedule: suggestion.cadence,
        prompt: suggestion.prompt,
        enabled: true,
        ...(suggestion.timezone ? { timezone: suggestion.timezone } : {}),
      })
      .catch((failure: unknown) =>
        toast.error(
          `Saved, but the suggested schedule could not be added: ${scheduleErrorMessage(failure)}`,
        ),
      )
  }

  return {
    template: suggestion ? { suggestion, keep, onKeep: setKeep } : null,
    onCreated,
  }
}
