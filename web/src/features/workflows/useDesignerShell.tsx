import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { IconButton, Note } from '../../patterns'
import type { BuilderShellProps } from '../../patterns/BuilderShell'
import type { StatusTone } from '../../patterns/statusWords'
import { DesignerChat } from './DesignerChat'
import { DiagramTab } from './DiagramTab'
import { UndoControl } from './UndoControl'
import { headVersion, savedBarFor, versionLine } from './designer'
import { ALL_OF, SHOW_KEY } from './keys'
import type { Role } from './useControls'
import type { WorkflowShow } from './types'

export function useDesignerShell({
  show,
  api,
  enabled,
  status,
  role,
  roleKnown,
  paused,
  onDone,
}: {
  show: WorkflowShow | undefined
  api: ApiClient
  enabled: boolean
  status: { label: string; tone: StatusTone }
  role: Role
  roleKnown: boolean
  paused: boolean
  onDone: () => void
}): BuilderShellProps | null {
  const queryClient = useQueryClient()
  const id = show?.artifact_id
  const [saved, setSaved] = useState<{ id: string; version: number } | null>(null)
  const refresh = useCallback(() => {
    if (!id) return
    void queryClient.invalidateQueries({ queryKey: SHOW_KEY(id) })
    void queryClient.invalidateQueries({ queryKey: [...ALL_OF(id), 'version'] })
  }, [queryClient, id])
  useEffect(() => {
    if (enabled) refresh()
  }, [enabled, refresh])

  if (!enabled || !show || !id) return null
  const bar = savedBarFor(saved?.id === id ? saved.version : null, headVersion(show))
  const owner = show.owner_name ? ` ${show.owner_name}` : ''
  const base = `/workflows/${encodeURIComponent(id)}`
  const barVersion = bar && show.active_version !== bar.target ? bar.target : null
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
    chat: (
      <DesignerChat
        artifactId={id}
        onChange={refresh}
        onSaved={(version) => setSaved({ id, version })}
      />
    ),
    configLabel: 'Diagram',
    configHint: versionLine(show),
    config: (
      <div className="tw:flex tw:flex-col tw:gap-4">
        {bar && barVersion !== null && (
          <Note
            tone="neutral"
            role="status"
            id="designer-saved"
            onDismiss={() => setSaved(null)}
            actions={
              roleKnown && (role === 'owner' || role === 'deputy')
                ? [
                    ...(role === 'owner' && !paused
                      ? [{ label: 'Review and activate', href: `${base}?activate=${barVersion}` }]
                      : []),
                    {
                      label: 'Check readiness',
                      href: `${base}?tab=readiness&version=${barVersion}`,
                    },
                  ]
                : undefined
            }
          >
            {bar.newer
              ? `Version ${saved?.version} was saved (not active). Version ${barVersion} is newer.`
              : `Version ${barVersion} saved (not active).`}
            {roleKnown &&
              paused &&
              (role === 'owner' || role === 'deputy'
                ? ' The workflow is paused, so no version can be activated until it is resumed.'
                : ` The workflow is paused. Ask the owner${owner} to resume it and activate version ${barVersion}.`)}
            {roleKnown &&
              !paused &&
              role !== 'owner' &&
              role !== 'deputy' &&
              ` Ask the owner${owner} to review and activate it.`}
          </Note>
        )}
        <UndoControl api={api} show={show} />
        <DiagramTab show={show} api={api} panel />
      </div>
    ),
  }
}
