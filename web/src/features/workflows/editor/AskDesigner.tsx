import { Button } from '@keboola/design'
import { AgnesSparkle } from '../../../patterns'

export type AskDesignerAbout = (name: string, title: string) => void

export interface DesignerAsk {
  ask: AskDesignerAbout
}

export function AskDesigner({
  designer,
  name,
  title,
}: {
  designer: DesignerAsk
  name: string
  title: string
}) {
  return (
    <Button
      type="button"
      variant="secondary"
      size="small"
      onClick={() => designer.ask(name, title)}
    >
      <AgnesSparkle size={14} />
      Ask the designer
    </Button>
  )
}
