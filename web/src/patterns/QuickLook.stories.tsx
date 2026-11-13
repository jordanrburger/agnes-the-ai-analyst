import { Button } from '@keboola/design'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { ArtifactCover } from './ArtifactCover'
import { QuickLook } from './QuickLook'

const items = ['Q3 revenue review', 'NPS verbatims, Q3', 'Warehouse cost breakdown']

function Demo() {
  const [index, setIndex] = useState(0)
  const [open, setOpen] = useState(true)
  return (
    <>
      <Button type="button" onClick={() => setOpen(true)}>
        Quick look
      </Button>
      <QuickLook
        open={open}
        title={items[index] ?? ''}
        meta="Dana Novak · updated last week"
        position={{ index, total: items.length }}
        onPrev={index > 0 ? () => setIndex(index - 1) : undefined}
        onNext={index < items.length - 1 ? () => setIndex(index + 1) : undefined}
        onClose={() => setOpen(false)}
        actions={
          <>
            <Button type="button" variant="secondary">
              Open page
            </Button>
            <Button type="button">Open</Button>
          </>
        }
      >
        <div style={{ borderRadius: 16, overflow: 'hidden' }}>
          <ArtifactCover title={items[index] ?? ''} kind="page" seed={items[index] ?? ''} />
        </div>
      </QuickLook>
    </>
  )
}

const meta = {
  title: 'Patterns/QuickLook',
  component: QuickLook,
  render: () => <Demo />,
  args: { open: true, title: '', children: null, onClose: () => undefined },
} satisfies Meta<typeof QuickLook>

export default meta
type Story = StoryObj<typeof meta>

export const Stepping: Story = {}
