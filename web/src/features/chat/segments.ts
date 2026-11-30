import { isMessageCall } from './messageCall'
import { notConnectedTarget } from './toolText'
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

const READINESS_TOOLS: ReadonlySet<string> = new Set([
  'server_info',
  'whoami',
  'get_me',
  'crm_whoami',
  'linear_whoami',
  'gh_get_me',
  'github_get_me',
])

const isReadinessTool = (tool: string) => READINESS_TOOLS.has(bareTool(tool))

export const isSilentTool = (tool: string) =>
  SILENT_TOOLS.has(bareTool(tool)) || isReadinessTool(tool)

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
        if (
          isReadinessTool(part.tool) &&
          part.state !== 'output-error' &&
          notConnectedTarget(part.result) === null
        )
          return last?.kind === 'text' ? [...out, { kind: 'gap', key: `gap-${index}` }] : out
        if (isSilentTool(part.tool)) return [...out, { kind: 'gap', key: `gap-${index}` }]
        if (
          last?.kind === 'steps' &&
          !isMessageCall(part) &&
          !last.parts.some((earlier) => isMessageCall(earlier))
        )
          return [...out.slice(0, -1), { ...last, parts: [...last.parts, part] }]
        return [...out, { kind: 'steps', key: `steps-${index}`, parts: [part] }]
      }
      if (!part.text) return out
      if (last?.kind === 'text')
        return [...out.slice(0, -1), { ...last, text: last.text + part.text }]
      return [...out, { kind: 'text', key: `text-${index}`, text: part.text }]
    }, [])
    .flatMap((segment) => (segment.kind === 'gap' ? [] : [segment]))

export const resultSegments = (segments: readonly Segment[]): Segment[] => {
  const lastSteps = segments.reduce(
    (last, segment, index) => (segment.kind === 'steps' ? index : last),
    -1,
  )
  const lastText = segments.reduce(
    (last, segment, index) => (segment.kind === 'text' ? index : last),
    -1,
  )
  const keep = lastText > lastSteps ? lastSteps : lastText - 1
  return segments.filter((segment, index) => segment.kind !== 'text' || index > keep)
}

export const messageText = (parts: readonly MessagePart[]) =>
  parts.flatMap((p) => (p.type === 'text' ? [p.text] : [])).join('')
