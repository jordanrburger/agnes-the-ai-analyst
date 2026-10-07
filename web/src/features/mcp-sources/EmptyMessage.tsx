import { Button } from '@keboola/design'

export function EmptyMessage({ onConnect }: { onConnect: () => void }) {
  return (
    <>
      <div className="big">No MCP sources registered</div>
      <div>
        Connect your first server from the catalog, or{' '}
        <a className="mcp-empty-link" href="/admin/mcp-sources/new?from=admin">
          add one by its URL
        </a>
        .
      </div>
      <div style={{ marginTop: 12 }}>
        <Button type="button" onClick={onConnect}>
          + Connect an MCP server
        </Button>
      </div>
    </>
  )
}
