import { Button } from '@keboola/design'
import { useMemo } from 'react'
import type { EditPreview } from '../types'

export type AskDesignerAbout = (name: string, title: string) => void

export interface DesignerAsk {
  ask: AskDesignerAbout
  added: ReadonlySet<string>
}

export function useDesignerAsk(
  ask: AskDesignerAbout | undefined,
  preview: Pick<EditPreview, 'changes'> | null,
): DesignerAsk | undefined {
  const steps = preview?.changes.steps
  return useMemo(() => {
    if (!ask) return undefined
    const added = new Set(
      (steps ?? []).filter((step) => step.change === 'added').map((step) => step.name),
    )
    return { ask, added }
  }, [ask, steps])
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
      disabledReason={
        designer.added.has(name)
          ? 'This step is not saved yet, so the designer cannot see it. Save your changes as a new version first.'
          : undefined
      }
      onClick={() => designer.ask(name, title)}
    >
      Ask the designer
    </Button>
  )
}
