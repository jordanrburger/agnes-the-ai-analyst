import { DropdownMenu, PromptInput } from '@keboola/design'
import { useState } from 'react'
import { useStoreHomeLabel } from './useStoreHome'

export type UploadAction = 'data' | 'store' | 'media' | 'artifact' | 'existing' | 'connection'

export type ConnectMode = 'agent' | 'mine'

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
  connection: ConnectMode | null,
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
  ...(connection === 'agent'
    ? [
        {
          action: 'connection' as const,
          label: 'Connection',
          hint: 'Let this agent work with a service such as Slack or Gmail',
        },
      ]
    : []),
  ...(connection === 'mine'
    ? [
        {
          action: 'connection' as const,
          label: 'Connections',
          hint: `See which services ${brand} can use for you, and connect more`,
        },
      ]
    : []),
]

export const PlusMenu = ({
  brand,
  artifacts,
  connection = null,
  disabled,
  mediaHint,
  onChoose,
}: {
  brand: string
  artifacts: boolean
  connection?: ConnectMode | null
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
