import type { ReactNode } from 'react'
import type { DiagramModel } from '../diagram'
import { humanize, isObj, type Obj } from '../present'
import type { ContractView, Definition, EditIssue, EditorCatalogue, EditorIcon } from '../types'
import {
  agentToolReference,
  allChoices,
  connectionBindings,
  firstSentence,
  problemNote,
  problemOf,
  toolGroup,
  type ConnectionToolChoices,
} from './connectionTools'

export type ProviderState = 'loading' | 'ready' | 'missing' | 'failed'
export type ProviderConnections = ReadonlyMap<string, ProviderState>

export type ToolFix = 'binding' | 'connections'

export interface ToolGap {
  provider: string
  note: string
  problem: string
  fixes: readonly ToolFix[]
  blocking: boolean
}

export type ToolGaps = ReadonlyMap<string, ToolGap>

export interface ToolChoice {
  value: string
  label: string
  help: string | undefined
  optionIndex: number | null
}

export interface ToolSystem {
  id: string
  label: string | null
  icon: EditorIcon | undefined
  provider: string | null
  note: ReactNode
  gap: ToolGap | null
  choices: ToolChoice[]
}

export const SHARED_LOGIN =
  'Only a connection where everyone signs in as themselves can serve an agent step.'

const OWNER_CONNECTION = 'owner_connection'

export function agentToolOptions(catalogue: EditorCatalogue | undefined): { value: string }[] {
  const field = catalogue?.kinds.agent?.fields.find((entry) => entry.key === 'tools')
  return field?.options ?? []
}

export function connectionProvider(contract: ContractView | undefined): string | null {
  return contract?.credential_source === OWNER_CONNECTION && contract.provider
    ? contract.provider
    : null
}

export function agentToolProviders(
  catalogue: EditorCatalogue | undefined,
  contracts: ReadonlyMap<string, ContractView>,
): string[] {
  const found = agentToolOptions(catalogue).flatMap((option) => {
    const provider = connectionProvider(contracts.get(option.value))
    return provider ? [provider] : []
  })
  return [...new Set(found)]
}

export function unboundProviders(
  providers: readonly string[],
  definition: Definition | undefined,
): string[] {
  const bound = new Set(connectionBindings(definition).map((entry) => entry.binding))
  return providers.filter((provider) => !bound.has(provider))
}

function providerLabel(provider: string, contracts: ReadonlyMap<string, ContractView>): string {
  for (const contract of contracts.values())
    if (contract.provider === provider && contract.service) return contract.service
  return humanize(provider)
}

function gapOf(
  provider: string,
  label: string,
  definition: Definition | undefined,
  tools: ConnectionToolChoices | undefined,
  states: ProviderConnections | undefined,
): ToolGap | null {
  if (connectionBindings(definition).some((entry) => entry.binding === provider)) {
    const choice = tools?.get(provider)
    if (choice?.state === 'hidden')
      return {
        provider,
        note: `The ${label} connection of this workflow is not one you can use.`,
        problem: `${label} cannot be read: the ${label} connection of this workflow is not one you can use. Turn the tool off or fix the connection.`,
        fixes: ['connections'],
        blocking: true,
      }
    if (choice?.state === 'failed')
      return {
        provider,
        note: problemOf(choice) ?? '',
        problem: '',
        fixes: [],
        blocking: false,
      }
    return null
  }
  if (states?.get(provider) !== 'missing') return null
  return {
    provider,
    note: `Not connected. Add a ${label} connection to this workflow to let the agent read ${label}.`,
    problem: `${label} cannot be read: this workflow is not connected to ${label}. Add a ${label} connection, or turn the tool off.`,
    fixes: ['binding', 'connections'],
    blocking: true,
  }
}

export function toolGaps(
  providers: readonly string[],
  contracts: ReadonlyMap<string, ContractView>,
  definition: Definition | undefined,
  tools: ConnectionToolChoices | undefined,
  states: ProviderConnections | undefined,
): ToolGaps {
  const out = new Map<string, ToolGap>()
  for (const provider of providers) {
    const gap = gapOf(provider, providerLabel(provider, contracts), definition, tools, states)
    if (gap) out.set(provider, gap)
  }
  return out
}

interface OptionLike {
  value: string
  label: string
  group?: string | null
}

export function agentToolSystems(
  options: readonly OptionLike[],
  contracts: ReadonlyMap<string, ContractView>,
  gaps: ToolGaps | undefined,
  tools: ConnectionToolChoices | undefined,
): ToolSystem[] {
  const systems = new Map<string, ToolSystem>()
  options.forEach((option, optionIndex) => {
    const contract = contracts.get(option.value)
    const label = option.group ?? contract?.service ?? null
    const id = `system:${label ?? ''}`
    const provider = connectionProvider(contract)
    const gap = provider ? (gaps?.get(provider) ?? null) : null
    const system = systems.get(id) ?? {
      id,
      label,
      icon: contract?.service_icon,
      provider,
      note: gap?.note ?? null,
      gap,
      choices: [],
    }
    system.choices.push({
      value: option.value,
      label: option.label,
      help: contract?.description,
      optionIndex,
    })
    systems.set(id, system)
  })
  for (const choice of allChoices(tools)) {
    const ready = choice.state === 'ready' && choice.personalLogin
    const note =
      choice.state === 'ready' && !choice.personalLogin ? SHARED_LOGIN : problemNote(choice)
    const entries = ready
      ? choice.tools.flatMap((tool) => {
          const value = agentToolReference(choice.binding, tool.name)
          return tool.readOnly && value
            ? [
                {
                  value,
                  label: `${tool.name} of ${humanize(choice.binding)}`,
                  help: firstSentence(tool.description) || undefined,
                  optionIndex: null,
                },
              ]
            : []
        })
      : []
    if (!note && entries.length === 0) continue
    systems.set(`connection:${choice.binding}`, {
      id: `connection:${choice.binding}`,
      label: toolGroup(choice.binding),
      icon: 'connection',
      provider: null,
      note: entries.length > 0 ? null : note,
      gap: null,
      choices: entries,
    })
  }
  return [...systems.values()]
}

function stepPath(model: DiagramModel, step: string): string | null {
  for (const meta of model.info.values())
    if (meta.stepKey === step && !meta.gate && meta.validatorPath !== undefined)
      return meta.validatorPath
  return null
}

export function toolIssues(
  model: DiagramModel,
  steps: ReadonlyMap<string, Obj>,
  contracts: ReadonlyMap<string, ContractView>,
  gaps: ToolGaps,
): EditIssue[] {
  if (gaps.size === 0) return []
  const out: EditIssue[] = []
  for (const [name, body] of steps) {
    if (!isObj(body) || !('agent' in body) || !Array.isArray(body.tools)) continue
    const at = stepPath(model, name)
    if (at === null) continue
    const seen = new Set<string>()
    for (const tool of body.tools) {
      const provider = typeof tool === 'string' ? connectionProvider(contracts.get(tool)) : null
      const gap = provider ? gaps.get(provider) : undefined
      if (!provider || !gap?.blocking || seen.has(provider)) continue
      seen.add(provider)
      out.push({ code: 'agent_tool_unusable', path: `${at}.tools`, message: gap.problem })
    }
  }
  return out
}
