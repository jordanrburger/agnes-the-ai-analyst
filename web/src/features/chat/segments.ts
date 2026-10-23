import type { MessagePart, ToolPart } from './model'

export type Segment =
  | { kind: 'text'; key: string; text: string }
  | { kind: 'steps'; key: string; parts: ToolPart[] }
  | { kind: 'decision'; key: string; requestId: string }

const bareTool = (tool: string) => tool.split('__').pop() ?? tool

const SILENT_TOOLS: ReadonlySet<string> = new Set([
  'AskUserQuestion',
  'remember',
  'remember_standing_instruction',
  'agnes_data_app_preview',
  'agnes_data_app_refresh',
  'agnes_data_app_close',
  'agnes_data_app_credentials',
])

export const isSilentTool = (tool: string) => SILENT_TOOLS.has(bareTool(tool))

type Draft = Segment | { kind: 'gap'; key: string }

export const segmentsOf = (parts: readonly MessagePart[]): Segment[] =>
  parts
    .reduce<Draft[]>((out, part, index) => {
      const last = out[out.length - 1]
      if (part.type === 'decision') {
        return [
          ...out,
          { kind: 'decision', key: `decision-${part.requestId}`, requestId: part.requestId },
        ]
      }
      if (part.type === 'tool') {
        if (isSilentTool(part.tool)) return [...out, { kind: 'gap', key: `gap-${index}` }]
        if (last?.kind === 'steps')
          return [...out.slice(0, -1), { ...last, parts: [...last.parts, part] }]
        return [...out, { kind: 'steps', key: `steps-${index}`, parts: [part] }]
      }
      if (!part.text) return out
      if (last?.kind === 'text')
        return [...out.slice(0, -1), { ...last, text: last.text + part.text }]
      return [...out, { kind: 'text', key: `text-${index}`, text: part.text }]
    }, [])
    .flatMap((segment) => (segment.kind === 'gap' ? [] : [segment]))

export const messageText = (parts: readonly MessagePart[]) =>
  parts.flatMap((p) => (p.type === 'text' ? [p.text] : [])).join('')
