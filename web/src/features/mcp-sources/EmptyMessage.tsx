import { AppLink } from '../../patterns/AppLink'
import { Button } from '@keboola/design'
import type { StateMessage } from '../../patterns'

export function emptyMessage(onConnect: () => void): StateMessage {
  return {
    title: 'No MCP sources yet',
    message: (
      <>
        Connect your first server from the catalog, or{' '}
        <AppLink href="/admin/mcp-sources/new?from=admin">add one by its URL</AppLink>.
      </>
    ),
    action: (
      <Button type="button" onClick={onConnect}>
        + Connect an MCP server
      </Button>
    ),
  }
}
