import type { McpConnectConfig } from './types'

export function otherEditorsMarkdown(config: McpConnectConfig): string {
  return `## Any other MCP editor\n\nPoint it at \`${config.endpoint_url}\` over SSE and send the token as an \`Authorization: Bearer\` header.`
}

export function editorList(config: McpConnectConfig): string {
  return config.editors.map((editor) => editor.label).join(', ')
}
