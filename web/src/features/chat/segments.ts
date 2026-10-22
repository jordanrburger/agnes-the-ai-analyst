import type { MessagePart, ToolPart } from './model'

export type Segment =
  | { kind: 'text'; key: string; text: string }
  | { kind: 'steps'; key: string; parts: ToolPart[] }

export const segmentsOf = (parts: readonly MessagePart[]): Segment[] =>
  parts.reduce<Segment[]>((out, part, index) => {
    const last = out[out.length - 1]
    if (part.type === 'tool') {
      if (last?.kind === 'steps')
        return [...out.slice(0, -1), { ...last, parts: [...last.parts, part] }]
      return [...out, { kind: 'steps', key: `steps-${index}`, parts: [part] }]
    }
    if (!part.text) return out
    if (last?.kind === 'text')
      return [...out.slice(0, -1), { ...last, text: last.text + part.text }]
    return [...out, { kind: 'text', key: `text-${index}`, text: part.text }]
  }, [])

export const messageText = (parts: readonly MessagePart[]) =>
  parts.flatMap((p) => (p.type === 'text' ? [p.text] : [])).join('')
