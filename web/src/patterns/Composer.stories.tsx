import type { Meta, StoryObj } from '@storybook/react-vite'
import { Database, FileText, History, Paperclip, Puzzle, Sparkles } from '@keboola/design/icons'
import { useState } from 'react'
import { Composer, ComposerAttachments, type ComposerMenuItem } from './Composer'

const meta = {
  title: 'Patterns/Composer',
  component: Composer,
  parameters: { layout: 'padded' },
} satisfies Meta<typeof Composer>

export default meta
type Story = StoryObj<typeof meta>

const ADD: ComposerMenuItem[] = [
  {
    id: 'data',
    label: 'Data file',
    hint: 'CSV, Parquet, Excel, land in your chat workspace',
    icon: <Database size={16} />,
    onSelect: () => {},
  },
  {
    id: 'skill',
    label: 'Skill, agent or plugin',
    hint: 'Lands in your Library; share it if you want to',
    icon: <Puzzle size={16} />,
    onSelect: () => {},
  },
  {
    id: 'doc',
    label: 'Image or document',
    hint: 'Or paste or drag one into the box',
    icon: <Paperclip size={16} />,
    onSelect: () => {},
  },
  {
    id: 'artifact',
    label: 'Artifact',
    hint: 'Agnes reads it with your next message',
    icon: <FileText size={16} />,
    onSelect: () => {},
  },
  {
    id: 'previous',
    label: 'Previous upload',
    hint: 'Reuse a file from another conversation',
    icon: <History size={16} />,
    onSelect: () => {},
  },
]

function Live(props: Partial<React.ComponentProps<typeof Composer>> & { startBusy?: boolean }) {
  const { startBusy = false, ...rest } = props
  const [value, setValue] = useState('')
  const [busy, setBusy] = useState(startBusy)
  return (
    <div style={{ maxWidth: 720 }}>
      <Composer
        label="Ask Agnes"
        placeholder="Ask Agnes anything…"
        value={value}
        onChange={setValue}
        onSubmit={() => {
          setValue('')
          setBusy(true)
        }}
        busy={busy}
        onStop={() => setBusy(false)}
        {...rest}
      />
    </div>
  )
}

export const Chat: Story = {
  args: { label: '', placeholder: '', value: '', onChange: () => {}, onSubmit: () => {} },
  parameters: {
    docs: {
      description: {
        story:
          'The one composer for every chat surface: Home, Chat and the agent page. The + menu adds files, skills and artifacts; the box grows to eight lines; Enter sends, Shift+Enter breaks a line. While Agnes works it beams and offers Stop.',
      },
    },
  },
  render: () => <Live addMenu={ADD} />,
}

export const HomeLarge: Story = {
  args: Chat.args,
  parameters: {
    docs: {
      description: {
        story:
          'Home uses the large size with a leading mark instead of the + menu until uploads land on Home.',
      },
    },
  },
  render: () => <Live size="large" lead={<Sparkles size={18} />} />,
}

export const Working: Story = {
  args: Chat.args,
  render: () => <Live addMenu={ADD} startBusy />,
}

function WithFilesDemo() {
  const [value, setValue] = useState('Summarise these')
  const [files, setFiles] = useState([
    { id: 'a', name: 'pipeline-q3.csv' },
    { id: 'b', name: 'board-notes.pdf' },
  ])
  return (
    <Composer
      size="large"
      label="Ask Agnes"
      placeholder="Ask Agnes anything…"
      value={value}
      onChange={setValue}
      onSubmit={() => {}}
      hasAttachments={files.length > 0}
      above={
        <ComposerAttachments
          items={files}
          onRemove={(id) => setFiles((all) => all.filter((f) => f.id !== id))}
        />
      }
    />
  )
}

export const WithFiles: Story = {
  args: { label: 'Ask Agnes', placeholder: '', value: '', onChange: () => {}, onSubmit: () => {} },
  render: () => <WithFilesDemo />,
}

export const SendDisabled: Story = {
  args: { label: '', placeholder: '', value: '', onChange: () => {}, onSubmit: () => {} },
  parameters: {
    docs: {
      description: {
        story:
          'The box stays open for typing and the draft is kept, but Send and Enter do nothing, for example while nothing is selected for Agnes to work on.',
      },
    },
  },
  render: () => <Live sendDisabled />,
}

function BlockedDraftDemo() {
  const [value, setValue] = useState('Make this paragraph friendlier')
  return (
    <div style={{ maxWidth: 720 }}>
      <Composer
        label="Ask Agnes"
        placeholder="Ask Agnes anything…"
        value={value}
        onChange={setValue}
        onSubmit={() => {}}
        sendDisabled
        hint="This proposal can no longer be changed, so this cannot be sent."
      />
    </div>
  )
}

export const BlockedDraft: Story = {
  args: { label: '', placeholder: '', value: '', onChange: () => {}, onSubmit: () => {} },
  parameters: {
    docs: {
      description: {
        story:
          'A typed draft that cannot be sent: Send stays blocked and the reason shows as text under the box, so keyboard and touch users read it too. The hint appears only while the draft is not empty.',
      },
    },
  },
  render: () => <BlockedDraftDemo />,
}
