import { ButtonInline } from '@keboola/design'
import { createElement, type ReactNode } from 'react'
import type { SelectOption } from '../../../patterns/FormPage'
import { humanize, isObj } from '../present'
import type { Definition } from '../types'

export const TOOL_READ = 'tool.read'
export const TOOL_WRITE = 'tool.write'

export interface ConnectionTool {
  name: string
  description: string
  schema: unknown
  readOnly: boolean
  mayCall: boolean
}

export interface ConnectionToolChoice {
  binding: string
  connection: string
  state: 'loading' | 'ready' | 'hidden' | 'failed'
  error?: string
  retry?: () => void
  personalLogin: boolean
  tools: readonly ConnectionTool[]
}

export type ConnectionToolChoices = ReadonlyMap<string, ConnectionToolChoice>

const BINDING_REF = /^\$bindings\.([a-z][a-z0-9_]*)$/
const AGENT_TOOL = /^[A-Za-z0-9_.:-]{1,80}$/

export function connectionBindings(
  definition: Definition | null | undefined,
): { binding: string; connection: string }[] {
  const bindings = isObj(definition?.bindings) ? definition.bindings : {}
  return Object.entries(bindings).flatMap(([binding, entry]) =>
    isObj(entry) && typeof entry.connection === 'string' && entry.connection !== ''
      ? [{ binding, connection: entry.connection }]
      : [],
  )
}

export function bindingOfReference(value: unknown): string | null {
  return typeof value === 'string' ? (BINDING_REF.exec(value)?.[1] ?? null) : null
}

export function callOf(tool: ConnectionTool): typeof TOOL_READ | typeof TOOL_WRITE {
  return tool.readOnly ? TOOL_READ : TOOL_WRITE
}

export function isToolCall(call: unknown): boolean {
  return call === TOOL_READ || call === TOOL_WRITE
}

export function toolGroup(binding: string): string {
  return `Tools of ${humanize(binding)}`
}

export const APPROVAL_HINT = 'Needs an approval before it runs.'
export const NO_GRANT = 'You cannot change things with this tool; ask an admin for the grant.'
export const LOADING_TOOLS = 'Loading the tools…'

export function toolHint(tool: ConnectionTool): string | undefined {
  return tool.readOnly ? undefined : APPROVAL_HINT
}

export function firstSentence(text: string): string {
  const trimmed = text.trim()
  const end = trimmed.search(/[.!?](\s|$)/)
  return end === -1 ? trimmed : trimmed.slice(0, end + 1)
}

export function toolLine(tool: ConnectionTool): string {
  return [firstSentence(tool.description), toolHint(tool)].filter(Boolean).join(' ')
}

export function toolUnavailable(tool: ConnectionTool): string | undefined {
  return tool.mayCall ? undefined : NO_GRANT
}

export function toolToken(binding: string, tool: string): string {
  return `connection-tool:${binding}:${tool}`
}

export function readyChoices(
  choices: ConnectionToolChoices | undefined,
): readonly ConnectionToolChoice[] {
  return [...(choices?.values() ?? [])].filter(
    (choice) => choice.state === 'ready' && choice.tools.length > 0,
  )
}

export function allChoices(
  choices: ConnectionToolChoices | undefined,
): readonly ConnectionToolChoice[] {
  return [...(choices?.values() ?? [])]
}

export function problemOf(choice: ConnectionToolChoice): string | null {
  const name = humanize(choice.binding)
  if (choice.state === 'loading') return LOADING_TOOLS
  if (choice.state === 'hidden')
    return `The tools of ${name} are not listed: it is a connection you can’t see. Ask an admin to share it with you.`
  if (choice.state === 'failed')
    return `The tools of ${name} could not be loaded. ${choice.error ?? ''}`.trim()
  if (choice.tools.length === 0)
    return `The tools of ${name} are not listed: it offers no tool you may use.`
  return null
}

export function problemNote(choice: ConnectionToolChoice): ReactNode {
  const text = problemOf(choice)
  if (text === null || choice.state !== 'failed' || !choice.retry) return text
  return createElement(
    'span',
    null,
    `${text} `,
    createElement(ButtonInline, { type: 'button', onClick: choice.retry }, 'Try again'),
  )
}

export function toolOptions(choices: ConnectionToolChoices | undefined): SelectOption[] {
  return readyChoices(choices).flatMap((choice) =>
    choice.tools.map((tool) => ({
      value: toolToken(choice.binding, tool.name),
      label: tool.name,
      hint: toolHint(tool),
      unavailable: toolUnavailable(tool),
      group: toolGroup(choice.binding),
    })),
  )
}

export function findTool(
  choices: ConnectionToolChoices | undefined,
  binding: string | null,
  name: string,
): ConnectionTool | undefined {
  if (!binding) return undefined
  return choices?.get(binding)?.tools.find((tool) => tool.name === name)
}

export function agentToolReference(binding: string, tool: string): string | null {
  return AGENT_TOOL.test(tool) ? `$bindings.${binding}.${tool}` : null
}
