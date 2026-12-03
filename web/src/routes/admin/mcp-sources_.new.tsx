import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo, useState } from 'react'
import { BuilderShell, Note } from '../../patterns'
import { mcpSourceBuilderApi } from '../../features/mcp-source-builder/api'
import { isDirty, saveBlocker } from '../../features/mcp-source-builder/draft'
import { registerLabel, saveFailure, saveSource } from '../../features/mcp-source-builder/save'
import { SourceForm } from '../../features/mcp-source-builder/SourceForm'
import {
  discardMcpDraft,
  readMcpDraft,
  writeMcpDraft,
} from '../../features/mcp-source-builder/storedDraft'
import { useMcpBuilder } from '../../features/mcp-source-builder/useMcpBuilder'
import { SaveButton } from '../../features/semantic-model-builder/SaveButton'
import { useBrand } from '../../brand'

export const Route = createFileRoute('/admin/mcp-sources_/new')({
  component: McpSourceBuilderRoute,
})

const intro = (
  brand: string,
) => `Hi! I will help you connect an MCP server. Tell me where it runs and how it signs in — for example, "a Jira server over HTTPS with a bearer token" — and I will fill in the connection on the right.

An **MCP source** is an outside server whose tools ${brand} offers to agents. You choose which of its tools to turn on and which groups may use them.`

function McpSourceBuilderRoute() {
  const brand = useBrand()
  const { api } = Route.useRouteContext()
  const client = useMemo(() => mcpSourceBuilderApi(api), [api])
  const [restored] = useState(readMcpDraft)
  const builder = useMcpBuilder(client, restored ?? undefined, restored?.messages)
  const { draft, tools, groupIds, groups } = builder
  const messages = builder.conversation.messages
  const [saving, setSaving] = useState(false)
  const [savedId, setSavedId] = useState<string | null>(restored?.savedId ?? null)
  const [message, setMessage] = useState<string | null>(null)

  useEffect(() => {
    if (!saving) writeMcpDraft({ draft, tools, groupIds, messages, savedId })
  }, [draft, tools, groupIds, messages, savedId, saving])

  const save = () => {
    setSaving(true)
    setMessage(null)
    saveSource(client, {
      draft,
      secret: builder.secret,
      tools,
      groupIds,
      groups: groups.data ?? [],
      savedId,
    })
      .then((url) => {
        discardMcpDraft()
        window.location.href = url
      })
      .catch((error: unknown) => {
        const failure = saveFailure(error)
        if (failure.savedId) setSavedId(failure.savedId)
        setMessage(failure.text)
        setSaving(false)
      })
  }

  const blocker = saveBlocker(draft)

  return (
    <BuilderShell
      header={{
        title: 'New MCP source',
        back: { href: '/admin/mcp-sources', label: 'MCP sources' },
        primaryAction: (
          <SaveButton
            verb={registerLabel(draft, tools, groupIds, groups.data ?? [])}
            saving={saving}
            busy={builder.checking}
            disabledReason={blocker ?? undefined}
            onSave={save}
          />
        ),
      }}
      conversation={builder.conversation}
      intro={intro(brand.full)}
      placeholder="Tell me about the server you want to connect…"
      config={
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
            groups={groups.data}
            groupsFailed={groups.isError}
            groupIds={groupIds}
            onGroupIdsChange={builder.setGroupIds}
            pending={saving}
          />
        </div>
      }
      configLabel="Configuration"
      configHint="the connection, its tools and who may use them, editable by hand"
      dirty={!saving && isDirty(draft)}
    />
  )
}
