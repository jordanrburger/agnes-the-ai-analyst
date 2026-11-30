import { useQuery } from '@tanstack/react-query'
import { useRouter } from '@tanstack/react-router'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { workflowsApi } from './api'
import { diagramModel } from './diagram'
import { contractMap } from './editor/ops'
import { DSL_KEY } from './keys'
import { workflowPage } from './paths'
import { RunOverlayDiagram } from './RunOverlay'
import type { Definition, WorkflowShow } from './types'

const NOTHING = (): void => {}

export function RunDiagram({
  api,
  show,
  runId,
  definition,
  version,
  canEdit,
}: {
  api: ApiClient
  show: WorkflowShow
  runId: string
  definition: Definition
  version: number
  canEdit: boolean
}) {
  const router = useRouter()
  const client = useMemo(() => workflowsApi(api), [api])
  const dsl = useQuery({
    queryKey: DSL_KEY(false),
    queryFn: () => client.dsl(false),
    staleTime: 5 * 60_000,
    retry: false,
  })
  const actions = useMemo(
    () =>
      new Map(
        [...contractMap(dsl.data?.contracts).values()].map((contract) => [
          contract.name,
          { title: contract.title, icon: contract.service_icon, service: contract.service },
        ]),
      ),
    [dsl.data],
  )
  const plain = useMemo(() => diagramModel(definition, { actions }), [definition, actions])
  const changeStep = useMemo(
    () =>
      canEdit
        ? {
            has: () => true,
            open: (key: string) =>
              void router.navigate({
                href: `${workflowPage(show.artifact_id, show.instance)}?tab=diagram&step=${encodeURIComponent(key)}`,
              }),
          }
        : undefined,
    [canEdit, router, show.artifact_id, show.instance],
  )
  return (
    <RunOverlayDiagram
      api={api}
      show={show}
      version={version}
      plain={plain}
      plainSelected={null}
      onPlainOpen={NOTHING}
      onShowVersion={NOTHING}
      chosen={runId}
      versionNote={false}
      actions={actions}
      changeStep={changeStep}
    />
  )
}
