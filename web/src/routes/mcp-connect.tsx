import { AppLink } from '../patterns/AppLink'
import { createFileRoute } from '@tanstack/react-router'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { ProseView } from '../patterns/ProseView'
import { StateView } from '../patterns/StateView'
import { LoadFailed } from '../patterns/LoadFailed'
import { mcpConnectApi } from '../features/mcp-connect/api'
import { GenerateTokenButton } from '../features/mcp-connect/GenerateTokenButton'
import { EditorSetup } from '../features/mcp-connect/EditorSetup'
import { editorList, otherEditorsMarkdown } from '../features/mcp-connect/setupMarkdown'
import { TokenStatus, type TokenState } from '../features/mcp-connect/TokenStatus'
import type { McpConnectConfig } from '../features/mcp-connect/types'
import { brandNames } from '../brand'

export const Route = createFileRoute('/mcp-connect')({
  component: McpConnectRoute,
})

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

function McpConnectRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => mcpConnectApi(api), [api])
  const config = useQuery({ queryKey: ['mcp-connect'], queryFn: client.config })
  const [token, setToken] = useState<string>()
  const issue = useMutation({
    meta: { success: { inPlace: true }, errorShownInline: true },
    mutationFn: client.issueToken,
    onSuccess: (issued) => setToken(issued.token),
  })
  const brand = brandNames(bootstrap.instance).full

  function tokenState(entity: McpConnectConfig): TokenState {
    if (issue.isPending) return { kind: 'pending' }
    if (issue.isError) return { kind: 'failed', message: errorMessage(issue.error) }
    if (token) return { kind: 'issued' }
    return { kind: 'idle', placeholder: entity.token_placeholder }
  }

  return (
    <ProseView<McpConnectConfig>
      query={config}
      header={(entity) => ({
        eyebrow: 'MCP',
        title: 'Connect your editor',
        subtitle: `Connect ${editorList(entity)} or any MCP editor to ${brand} — no browser sign-in.`,
        actions: (
          <GenerateTokenButton
            issued={token !== undefined}
            pending={issue.isPending}
            onGenerate={() => issue.mutate()}
          />
        ),
      })}
      notes={(entity) => (
        <>
          <TokenStatus state={tokenState(entity)} />
          <EditorSetup config={entity} token={token} />
        </>
      )}
      source={otherEditorsMarkdown}
      loading="Loading editor setup…"
      failed={<LoadFailed what="the editor setup" query={config} />}
      notFound={
        <StateView
          state="not_found"
          message="Connecting an editor is turned off on this instance."
          action={<AppLink href="/">Back to home</AppLink>}
        />
      }
    />
  )
}
