import { PromptInput } from '@keboola/design'
import { DropdownMenu } from '../../patterns/DropdownMenu'
import { FileText, History, Paperclip, Plug, Puzzle, Table2 } from '@keboola/design/icons'
import { Fragment, useState, type ReactNode } from 'react'
import { pickFiles } from '../../patterns/pickFiles'
import { DATA_ACCEPT } from './uploadCopy'

export type UploadAction = 'data' | 'store' | 'media' | 'artifact' | 'existing' | 'connection'

export type ConnectMode = 'agent' | 'mine'

interface Entry {
  key: string
  label: string
  icon: ReactNode
  dialog: boolean
  onSelect: () => void
}

const ICON = 16

const DATA_EXTENSIONS = Object.values(DATA_ACCEPT).flat().join(',')

export const uploadAccept = (mediaAccept: string | undefined) =>
  mediaAccept ? `${DATA_EXTENSIONS},${mediaAccept}` : DATA_EXTENSIONS

export const PlusMenu = ({
  artifacts,
  connection = null,
  disabled,
  mediaAccept,
  onFiles,
  onChoose,
}: {
  artifacts: boolean
  connection?: ConnectMode | null
  disabled: boolean
  mediaAccept: string | undefined
  onFiles: (files: File[]) => void
  onChoose: (action: UploadAction) => void
}) => {
  const [open, setOpen] = useState(false)
  const choose = (action: UploadAction) => () => onChoose(action)
  const attach: Entry[] = [
    {
      key: 'upload',
      label: 'Upload files',
      icon: <Paperclip size={ICON} />,
      dialog: false,
      onSelect: () => pickFiles(uploadAccept(mediaAccept), onFiles),
    },
    {
      key: 'existing',
      label: 'From another chat',
      icon: <History size={ICON} />,
      dialog: true,
      onSelect: choose('existing'),
    },
    ...(artifacts
      ? [
          {
            key: 'artifact',
            label: 'Artifact',
            icon: <FileText size={ICON} />,
            dialog: true,
            onSelect: choose('artifact'),
          },
        ]
      : []),
  ]
  const setUp: Entry[] = [
    {
      key: 'data',
      label: 'Spreadsheet to query',
      icon: <Table2 size={ICON} />,
      dialog: true,
      onSelect: choose('data'),
    },
    {
      key: 'store',
      label: 'Skill, agent or plugin',
      icon: <Puzzle size={ICON} />,
      dialog: true,
      onSelect: choose('store'),
    },
    ...(connection
      ? [
          {
            key: 'connection',
            label: connection === 'agent' ? 'Connect a service' : 'Connections',
            icon: <Plug size={ICON} />,
            dialog: true,
            onSelect: choose('connection'),
          },
        ]
      : []),
  ]
  return (
    <DropdownMenu open={open} onOpenChange={setOpen}>
      <DropdownMenu.Trigger asChild>
        <PromptInput.MenuTrigger open={open} disabled={disabled} />
      </DropdownMenu.Trigger>
      <DropdownMenu.Content align="start" side="top" collisionPadding={16}>
        {[attach, setUp].map((group, index) => (
          <Fragment key={index}>
            {index > 0 && <DropdownMenu.Separator />}
            {group.map((entry) => (
              <DropdownMenu.Item
                key={entry.key}
                icon={entry.icon}
                asModalTrigger={entry.dialog}
                onSelect={entry.onSelect}
              >
                {entry.label}
              </DropdownMenu.Item>
            ))}
          </Fragment>
        ))}
      </DropdownMenu.Content>
    </DropdownMenu>
  )
}
