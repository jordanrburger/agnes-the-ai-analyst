import { FormGroup, Label, Select } from '@keboola/design'
import { useId, useState } from 'react'
import { AppLink, SetupCopyChip } from '../../patterns'
import type { ToolChoice } from './tools'

const EXAMPLE_QUESTION = 'Who approves exceptions to our purchasing policy?'

const FINDINGS = [
  { value: 'match', label: 'The tool call and citation match' },
  { value: 'missing', label: 'No matching tool call' },
  { value: 'denied', label: 'The tool refused access' },
  { value: 'citation', label: 'The citation points elsewhere' },
]

const CLAUDE_SKILLS_DOCS = 'https://claude.com/changelog/mcp-servers-now-deliver-skills'
const CODE_SKILLS_DOCS = 'https://code.claude.com/docs/en/mcp#use-skills-from-mcp-servers'

function ClientSupport({ choice, brand }: { choice: ToolChoice; brand: string }) {
  const docs = choice === 'claude-code' ? CODE_SKILLS_DOCS : CLAUDE_SKILLS_DOCS
  if (choice === 'other') {
    return (
      <p>
        Check your client’s Skills over MCP support. If skills are unavailable, ask it to use{' '}
        {brand} by name.
      </p>
    )
  }
  return (
    <p>
      {choice === 'claude-code'
        ? 'Check that your local Claude Code session, model and organization settings support MCP skills.'
        : 'Claude on the web needs an eligible plan and workspace policy. Desktop chat does not load connector skills.'}{' '}
      <AppLink href={docs} external>
        Check current Claude support
      </AppLink>
      . If skills are unavailable, ask Claude to use {brand} by name.
    </p>
  )
}

export function VerifySkillUse({ choice, brand }: { choice: ToolChoice; brand: string }) {
  const [finding, setFinding] = useState('')
  const id = useId()
  const feedback: Record<string, string> = {
    match:
      'You confirmed the tool and source used in this answer. Try another question in a new conversation to check how often the client chooses the same route.',
    missing: `The source is unknown. A downloaded skill only shows that the client requested its instructions. Try selecting the skill by name, or ask the client to use ${brand} explicitly.`,
    denied:
      'Check the account and its access to the collection or document, then try the same question again.',
    citation:
      'Open the passage returned by the tool. Repeat the question and ask the client to cite that passage.',
  }
  return (
    <>
      <ClientSupport choice={choice} brand={brand} />
      <p>In a compatible client, check that the skill appears under {brand} before trying it.</p>
      <p>
        Keep both {brand} and the direct SharePoint connector enabled if your team uses both. In a
        new conversation, ask a question without naming either connector. Pick something you can
        check against a known document.
      </p>
      <SetupCopyChip value={EXAMPLE_QUESTION} label="example question" />
      <p>
        In the client’s activity, find the call that opened the document through {brand}. Compare
        the answer’s citation with the passage returned by that call.
      </p>
      <FormGroup>
        <Label htmlFor={id}>What did you observe in the client?</Label>
        <Select
          id={id}
          items={FINDINGS}
          placeholder="Choose an observation"
          value={finding || undefined}
          onValueChange={(value) => setFinding(value ?? '')}
        />
      </FormGroup>
      <div role="status">{finding && <p>{feedback[finding]}</p>}</div>
    </>
  )
}
