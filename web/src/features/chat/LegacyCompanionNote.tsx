import { Button } from '@keboola/design'

export const LegacyCompanionNote = ({
  brand,
  busy,
  onContinue,
}: {
  brand: string
  busy: boolean
  onContinue: () => void
}) => (
  <p className="tw:m-0 tw:text-sm">
    <Button
      variant="invisible"
      size="small"
      onClick={onContinue}
      disabled={busy}
      title={`An older Ask ${brand} conversation: copy it into a new chat`}
    >
      Continue in a new chat
    </Button>
  </p>
)
