import type { TranscriptMessage } from '../agents-list/api'

type Part = Record<string, unknown>

export interface ToolStep {
  key: string
  tool: string
  name: string
  command: string
  failed: boolean
}

export interface StepActivityModel {
  task: string | null
  tools: ToolStep[]
  reply: string | null
}

function textOf(part: Part): string | null {
  return part.type === 'text' && !part.notice && typeof part.text === 'string' && part.text !== ''
    ? part.text
    : null
}

export function toolName(tool: string): string {
  return tool.replace(/^mcp__[^_]+__/, '').replace(/[_-]+/g, ' ')
}

export function activityOf(messages: readonly TranscriptMessage[]): StepActivityModel {
  let task: string | null = null
  let reply: string | null = null
  const tools: ToolStep[] = []
  for (const message of messages) {
    for (const part of message.parts as Part[]) {
      if (part.type === 'tool' && typeof part.tool === 'string') {
        const args = part.args as { command?: unknown } | undefined
        tools.push({
          key: `${message.id}:${tools.length}`,
          tool: part.tool,
          name: toolName(part.tool),
          command: typeof args?.command === 'string' ? args.command : '',
          failed: part.is_error === true || part.state === 'output-error',
        })
        continue
      }
      const text = textOf(part)
      if (text === null) continue
      if (message.role === 'user') task ??= text
      else reply = text
    }
  }
  return { task, tools, reply }
}
