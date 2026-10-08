import { Button } from '@keboola/design'

export interface GenerateTokenButtonProps {
  issued: boolean
  pending: boolean
  onGenerate: () => void
}

export function GenerateTokenButton({ issued, pending, onGenerate }: GenerateTokenButtonProps) {
  return (
    <Button type="button" variant="primary" disabled={pending} onClick={onGenerate}>
      {issued ? 'Regenerate token' : 'Generate connector token'}
    </Button>
  )
}
