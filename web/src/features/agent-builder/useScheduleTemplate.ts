import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import { localTimeZone } from '../../patterns'
import { toast } from '../../patterns/toast'
import type { BuilderAgent, PageContext } from '../agent-settings/model'
import {
  builderSchedulesApi,
  scheduleErrorMessage,
  templateSchedule,
  templateScheduleBodies,
} from '../agent-settings/schedules'

export function useScheduleTemplate(
  api: ApiClient,
  context: PageContext | undefined,
  isNew: boolean,
) {
  const [keep, setKeep] = useState(true)
  const fields = context?.template_prefill?.fields
  const suggestion = useMemo(
    () =>
      isNew
        ? templateSchedule(fields?.suggested_schedule, fields?.name, localTimeZone(), new Date())
        : null,
    [fields, isNew],
  )

  const onCreated = async (created: BuilderAgent) => {
    if (!suggestion || !keep || !created.slug) return
    const slug = created.slug
    const client = builderSchedulesApi(api)
    const [first, fallback] = templateScheduleBodies(suggestion)
    await client
      .create(slug, first)
      .catch((failure: unknown) => {
        if (fallback && failure instanceof ApiError && failure.status === 501)
          return client.create(slug, fallback)
        throw failure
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
