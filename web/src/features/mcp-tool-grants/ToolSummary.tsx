import { AppLink } from '../../patterns/AppLink'
import { Badge } from '@keboola/design'
import type { MCPToolDetail } from './types'

export function ToolSummary({ tool }: { tool: MCPToolDetail }) {
  const name = tool.exposed_name || tool.original_name || tool.tool_id
  const upstream =
    tool.original_name && tool.exposed_name && tool.original_name !== tool.exposed_name
      ? tool.original_name
      : null
  return (
    <div id="tool-summary" className="tw:mt-4 tw:mb-6 tw:flex tw:flex-col tw:gap-1.5">
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        <span className="tw:font-mono tw:text-base tw:font-semibold tw:text-foreground">
          {name}
        </span>
        {tool.mode && (
          <Badge variant="pill" color="gray-inverse">
            {tool.mode}
          </Badge>
        )}
        {tool.mutating && (
          <Badge variant="pill" color="amber-inverse">
            Mutating · per-group opt-in
          </Badge>
        )}
      </div>
      {(tool.source_id || upstream) && (
        <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-x-3 tw:text-sm tw:text-muted-foreground">
          {tool.source_id && (
            <span>
              Source{' '}
              <AppLink href={`/admin/mcp-sources/${encodeURIComponent(tool.source_id)}`}>
                {tool.source_id}
              </AppLink>
            </span>
          )}
          {upstream && <span>Upstream name {upstream}</span>}
        </div>
      )}
    </div>
  )
}
