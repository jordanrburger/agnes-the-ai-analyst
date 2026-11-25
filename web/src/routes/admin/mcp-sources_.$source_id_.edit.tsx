import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState } from 'react'
import { BuilderShell, Note, StateView } from '../../patterns'
import { mcpSourceBuilderApi } from '../../features/mcp-source-builder/api'
import {
  editBlocker,
  isEdited,
  loadBaseline,
  memberAccessUnsaved,
  saveEdit,
} from '../../features/mcp-source-builder/edit'
import { SourceForm } from '../../features/mcp-source-builder/SourceForm'
import { useMcpBuilder } from '../../features/mcp-source-builder/useMcpBuilder'
import { errorMessage } from '../../features/mcp-sources/api'
import { SaveButton } from '../../features/semantic-model-builder/SaveButton'

export const Route = createFileRoute('/admin/mcp-sources_/$source_id_/edit')({
  component: EditMcpSourceRoute,
})

const INTRO = `Tell me what to change about this server — its address, how it signs in, which tools agents may call or which groups may use them — and I will update the configuration on the right. Nothing is saved until you press Save.`

function EditMcpSourceRoute() {
  const { api } = Route.useRouteContext()
  const { source_id } = Route.useParams()
  const client = useMemo(() => mcpSourceBuilderApi(api), [api])
  const baseline = useQuery({
    queryKey: ['mcp-source-edit', source_id],
    queryFn: () => loadBaseline(client, source_id),
    staleTime: Infinity,
  })
  const builder = useMcpBuilder(client)
  const { draft, tools, groupIds, seed } = builder
  const [saving, setSaving] = useState(false)
  const [message, setMessage] = useState<string | null>(null)

  const seeded = useRef(false)
  useEffect(() => {
    if (baseline.data && !seeded.current) {
      seeded.current = true
      seed({
        ...baseline.data,
        stored: new Map(
          [...baseline.data.toolIds].map(([name, row]) => [name, row.enabled] as const),
        ),
      })
    }
  }, [baseline.data, seed])

  const loaded = baseline.data
  const save = () => {
    if (!loaded) return
    setSaving(true)
    setMessage(null)
    saveEdit(client, loaded, input)
      .then((url) => {
        window.location.href = url
      })
      .catch((error: unknown) => {
        setMessage(errorMessage(error, 'Could not save the changes.'))
        void baseline.refetch().finally(() => setSaving(false))
      })
  }

  const blocker = loaded ? editBlocker(loaded, draft) : null
  const input = { draft, secret: builder.secret, tools, groupIds }
  const edited = loaded ? isEdited(loaded, input) : false
  const accessUnsaved = loaded ? memberAccessUnsaved(loaded, input) : false
  const name = loaded?.name

  return (
    <BuilderShell
      header={{
        title: name ? `Edit ${name}` : 'Edit MCP source',
        back: {
          href: `/admin/mcp-sources/${encodeURIComponent(source_id)}`,
          label: name ?? 'MCP source',
        },
        primaryAction: (
          <SaveButton
            verb="Save changes"
            saving={saving}
            busy={!loaded || builder.checking}
            disabledReason={
              blocker ?? (loaded && !edited && !accessUnsaved ? 'Nothing to save yet.' : undefined)
            }
            onSave={save}
          />
        ),
      }}
      conversation={builder.conversation}
      intro={INTRO}
      placeholder="Tell me what to change…"
      config={
        baseline.isPending ? (
          <StateView state="loading" message="Loading the source…" />
        ) : baseline.isError ? (
          <Note tone="danger" heading="Could not open this source for editing">
            {errorMessage(baseline.error, 'unknown error')}
          </Note>
        ) : (
          <div className="tw:flex tw:flex-col tw:gap-3">
            {message && (
              <Note tone="warn" heading="Not everything was saved">
                {message}
              </Note>
            )}
            {blocker && !message && <Note tone="neutral">{blocker}</Note>}
            <SourceForm
              draft={draft}
              onChange={builder.setDraft}
              secret={builder.secret}
              onSecretChange={builder.setSecret}
              tools={tools}
              onToolsChange={builder.setTools}
              checking={builder.checking}
              checkError={builder.checkError}
              onCheck={builder.check}
              groups={builder.groups.data}
              groupsFailed={builder.groups.isError}
              groupIds={groupIds}
              onGroupIdsChange={builder.setGroupIds}
              partialGroupIds={loaded?.partialGroupIds}
              accessUnsaved={accessUnsaved}
              pending={saving}
            />
          </div>
        )
      }
      configLabel="Configuration"
      configHint="the connection, its tools and who may use them, editable by hand"
      dirty={!saving && edited}
    />
  )
}
