import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect } from 'react'
import type { ApiClient } from '../../api/client'
import { IconButton } from '../../patterns'
import type { BuilderShellProps } from '../../patterns/BuilderShell'
import type { StatusTone } from '../../patterns/statusWords'
import { DesignerChat } from './DesignerChat'
import { DiagramTab } from './DiagramTab'
import { UndoControl } from './UndoControl'
import { versionLine } from './designer'
import { ALL_OF, SHOW_KEY } from './keys'
import type { WorkflowShow } from './types'

export function useDesignerShell({
  show,
  api,
  enabled,
  status,
  onDone,
}: {
  show: WorkflowShow | undefined
  api: ApiClient
  enabled: boolean
  status: { label: string; tone: StatusTone }
  onDone: () => void
}): BuilderShellProps | null {
  const queryClient = useQueryClient()
  const id = show?.artifact_id
  const refresh = useCallback(() => {
    if (!id) return
    void queryClient.invalidateQueries({ queryKey: SHOW_KEY(id) })
    void queryClient.invalidateQueries({ queryKey: [...ALL_OF(id), 'version'] })
  }, [queryClient, id])
  useEffect(() => {
    if (enabled) refresh()
  }, [enabled, refresh])

  if (!enabled || !show || !id) return null
  return {
    header: {
      eyebrow: 'Workflow designer',
      title: show.title?.trim() || 'Untitled workflow',
      back: { href: `/workflows/${id}`, label: 'Back to the workflow' },
      status,
      primaryAction: (
        <IconButton
          variant="secondary"
          label="Close the designer and go back to the workflow"
          onClick={onDone}
        >
          Done
        </IconButton>
      ),
    },
    chatLabel: 'Designer chat',
    chat: <DesignerChat artifactId={id} onChange={refresh} />,
    configLabel: 'Diagram',
    configHint: versionLine(show),
    config: (
      <div className="tw:flex tw:flex-col tw:gap-4">
        <UndoControl api={api} show={show} />
        <DiagramTab show={show} api={api} panel />
      </div>
    ),
  }
}
