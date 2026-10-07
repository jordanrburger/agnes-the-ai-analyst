import type { McpConnectConfig } from './types'

export function setupMarkdown(config: McpConnectConfig, token?: string): string {
  return config.editors
    .map((editor) => {
      const snippet = token
        ? editor.snippet.replaceAll(config.token_placeholder, token)
        : editor.snippet
      return `## ${editor.label}\n\n\`\`\`${editor.language}\n${snippet}\n\`\`\`\n\n${editor.hint}`
    })
    .join('\n\n')
}

export function editorList(config: McpConnectConfig): string {
  return config.editors.map((editor) => editor.label).join(', ')
}
