import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { CodeBlock, FactList, StateView } from '../../patterns'
import { DialogShell } from '../../patterns/DialogShell'
import type { SessionAnalysisApi } from './api'

function vocabulary(values: string[]): string {
  return values.length ? values.join(', ') : '—'
}

function Disclosure({ client }: { client: SessionAnalysisApi }) {
  const query = useQuery({
    queryKey: ['admin-session-analysis', 'prompt-disclosure'],
    queryFn: () => client.promptDisclosure(),
  })
  if (query.isPending) return <StateView state="loading" message="Loading the prompt…" />
  if (query.isError) return <StateView state="failed" message="Could not load the prompt." />
  const data = query.data
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <CodeBlock
        code={data.system_prompt}
        label={`Extraction prompt — version ${data.prompt_version}`}
      />
      <CodeBlock
        code={data.transcript_abridgement}
        label="What the model is told when a long transcript is shortened"
      />
      {data.brain_use_section ? (
        <CodeBlock
          code={data.brain_use_section}
          label="Added for conversations that received a Brain definition"
        />
      ) : null}
      <FactList
        facts={[
          { label: 'Task categories', value: vocabulary(data.task_categories) },
          { label: 'Outcome types', value: vocabulary(data.outcome_types) },
          { label: 'Failure types', value: vocabulary(data.failure_types) },
          { label: 'Sentiments', value: vocabulary(data.sentiments) },
        ]}
      />
    </div>
  )
}

export function PromptDialog({
  client,
  open,
  onClose,
}: {
  client: SessionAnalysisApi
  open: boolean
  onClose: () => void
}) {
  return (
    <DialogShell
      open={open}
      size="wide"
      title="Prompt & vocabularies"
      body="What actually produces these numbers: the live extraction prompt, what the model is told about shortened transcripts, and the four closed vocabularies the model chooses from."
      onDismiss={onClose}
      actions={
        <Button variant="invisible" onClick={onClose}>
          Close
        </Button>
      }
    >
      {open && <Disclosure client={client} />}
    </DialogShell>
  )
}
