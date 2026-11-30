import { useRouter } from '@tanstack/react-router'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { diagramModel } from './diagram'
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
  const plain = useMemo(() => diagramModel(definition), [definition])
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
      changeStep={changeStep}
    />
  )
}
