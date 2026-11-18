import { DropdownMenu, PromptInput } from '@keboola/design'
import { useState } from 'react'
import { useStoreHomeLabel } from './useStoreHome'

export type UploadAction = 'data' | 'store' | 'media' | 'artifact' | 'existing' | 'connection'

interface Entry {
  action: UploadAction
  label: string
  hint: string
}

const entries = (
  brand: string,
  artifacts: boolean,
  mediaHint: string | undefined,
  homeLabel: string,
  connection: boolean,
): Entry[] => [
  { action: 'data', label: 'Data file', hint: 'CSV, Parquet, Excel — land in your chat workspace' },
  {
    action: 'store',
    label: 'Skill / Agent / Plugin',
    hint: `Lands in your ${homeLabel} — share it if you want to`,
  },
  {
    action: 'media',
    label: 'Image / Document',
    hint: mediaHint
      ? `${mediaHint} — or just paste or drag one into the box`
      : 'Or just paste or drag one into the box',
  },
  ...(artifacts
    ? [
        {
          action: 'artifact' as const,
          label: 'Artifact',
          hint: `Attach a document you can read — ${brand} reads it with your next message`,
        },
      ]
    : []),
  {
    action: 'existing',
    label: 'Previous upload',
    hint: 'Reuse a file from one of your other conversations',
  },
  ...(connection
    ? [
        {
          action: 'connection' as const,
          label: 'Connection',
          hint: 'Let this agent work with a service such as Slack or Gmail',
        },
      ]
    : []),
]

export const PlusMenu = ({
  brand,
  artifacts,
  connection = false,
  disabled,
  mediaHint,
  onChoose,
}: {
  brand: string
  artifacts: boolean
  connection?: boolean
  disabled: boolean
  mediaHint: string | undefined
  onChoose: (action: UploadAction) => void
}) => {
  const [open, setOpen] = useState(false)
  const homeLabel = useStoreHomeLabel()
  return (
    <DropdownMenu open={open} onOpenChange={setOpen}>
      <DropdownMenu.Trigger asChild>
        <PromptInput.MenuTrigger open={open} disabled={disabled} />
      </DropdownMenu.Trigger>
      <DropdownMenu.Content
        align="start"
        side="top"
        collisionPadding={16}
        className="tw:w-80"
        style={{ maxWidth: 'calc(100vw - 2rem)' }}
      >
        {entries(brand, artifacts, mediaHint, homeLabel, connection).map((entry) => (
          <DropdownMenu.Item
            key={entry.action}
            asModalTrigger
            onSelect={() => onChoose(entry.action)}
          >
            <span className="tw:flex tw:flex-col">
              <span>{entry.label}</span>
              <span className="tw:text-xs tw:text-muted-foreground">{entry.hint}</span>
            </span>
          </DropdownMenu.Item>
        ))}
      </DropdownMenu.Content>
    </DropdownMenu>
  )
}
