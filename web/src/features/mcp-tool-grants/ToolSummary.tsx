import { Badge } from '@keboola/design'
import type { MCPToolDetail } from './types'

export function ToolSummary({ tool }: { tool: MCPToolDetail }) {
  const name = tool.exposed_name || tool.original_name || tool.tool_id
  const upstream =
    tool.original_name && tool.exposed_name && tool.original_name !== tool.exposed_name
      ? tool.original_name
      : null
  return (
    <div className="tw:mb-3 tw:flex tw:flex-wrap tw:items-center tw:gap-2 tw:text-sm tw:text-muted-foreground">
      <span className="tw:font-mono tw:font-semibold">{name}</span>
      {upstream && <span>upstream {upstream}</span>}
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
      {tool.source_id && (
        <span>
          Source{' '}
          <a href={`/admin/mcp-sources/${encodeURIComponent(tool.source_id)}`}>{tool.source_id}</a>
        </span>
      )}
    </div>
  )
}
