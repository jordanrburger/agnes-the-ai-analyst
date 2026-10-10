import { CopyField } from '@keboola/design'

export function AgentPrompt({ prompt }: { prompt: string }) {
  return (
    <CopyField.Root value={prompt} maxLines={8}>
      <CopyField.Label>Prompt to give your agent</CopyField.Label>
      <CopyField.Box>
        <CopyField.Children>{prompt}</CopyField.Children>
        <CopyField.Button />
      </CopyField.Box>
    </CopyField.Root>
  )
}
