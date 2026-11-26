import type { ToolPart } from './model'
import { plainToolName } from './stepLabels'

const LOOKUP_TOOLS: ReadonlySet<string> = new Set(['query', 'artifact_query', 'crm_query'])

const LOOKUP_COMMAND = /^\s*agnes\s+(query|snapshot\s+query)\b/

export const isBashLookup = (part: ToolPart) => {
  const command = typeof part.args.command === 'string' ? part.args.command : ''
  return plainToolName(part.tool) === 'Bash' && LOOKUP_COMMAND.test(command)
}

export const isDataLookup = (part: ToolPart) =>
  LOOKUP_TOOLS.has(plainToolName(part.tool)) || isBashLookup(part)
