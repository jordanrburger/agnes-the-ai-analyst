import { createFileRoute, useLocation } from '@tanstack/react-router'
import { useEffect } from 'react'
import { resultsFromSearch } from '../../../../features/report-action/api'
import { useReportActionPage } from '../../../../features/report-action/ReportActionPage'
import { DetailPage } from '../../../../patterns'
import type { ActionEntity } from '../../../../features/report-action/api'
import { useValidatedSearch } from '../../../../useValidatedSearch'

type ActionSearch = { preview?: string; run?: string; v?: number }

export const Route = createFileRoute('/artifacts/$artifact_id/actions/$action_id')({
  validateSearch: (raw: Record<string, unknown>): ActionSearch => ({
    ...(typeof raw.preview === 'string' && raw.preview !== '' ? { preview: raw.preview } : {}),
    ...(typeof raw.run === 'string' && raw.run !== '' ? { run: raw.run } : {}),
    ...(Number.isInteger(Number(raw.v)) && Number(raw.v) > 0 ? { v: Number(raw.v) } : {}),
  }),
  remountDeps: ({ params }) => `${params.artifact_id}/${params.action_id}`,
  component: ReportActionRoute,
})

function ReportActionRoute() {
  const { artifact_id, action_id } = Route.useParams()
  const { preview, run, v } = useValidatedSearch(Route)
  const { api, bootstrap } = Route.useRouteContext()
  const searchStr = useLocation().searchStr
  useEffect(() => {
    document.title = `Report action — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])
  const page = useReportActionPage({
    api,
    artifactId: artifact_id,
    actionId: action_id,
    previewParam: preview,
    runParam: run,
    reportVersion: v,
    results: resultsFromSearch(searchStr),
  })
  return <DetailPage<ActionEntity> {...page} />
}
