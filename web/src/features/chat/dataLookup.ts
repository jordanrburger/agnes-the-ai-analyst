import type { ToolPart } from './model'
import { plainToolName } from './stepLabels'

const LOOKUP_TOOLS: ReadonlySet<string> = new Set(['query', 'artifact_query', 'crm_query'])

const LOOKUP_COMMAND = /^\s*agnes\s+(query|snapshot\s+query)\b/

const SAMPLING_COMMAND = /^\s*agnes\s+(describe|sample)\b/

const commandOf = (part: ToolPart) =>
  plainToolName(part.tool) === 'Bash' && typeof part.args.command === 'string'
    ? part.args.command
    : ''

export const isBashLookup = (part: ToolPart) => LOOKUP_COMMAND.test(commandOf(part))

export const isBashRowRead = (part: ToolPart) =>
  isBashLookup(part) || SAMPLING_COMMAND.test(commandOf(part))

export const isDataLookup = (part: ToolPart) =>
  LOOKUP_TOOLS.has(plainToolName(part.tool)) || isBashLookup(part)
