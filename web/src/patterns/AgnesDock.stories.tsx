import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { DockHeader, DockLauncher, DockSeam, DockWindow } from './AgnesDock'
import type { DockPlacement } from './agnesDockLayout'

const meta = {
  title: 'Patterns/AgnesDock',
  component: DockHeader,
  args: {
    title: 'Why did Total Revenue change from May to June?',
    onHide: () => undefined,
    placements: null,
  },
} satisfies Meta<typeof DockHeader>

export default meta
type Story = StoryObj<typeof meta>

function Placed({ start }: { start: DockPlacement }) {
  const [current, setCurrent] = useState<DockPlacement>(start)
  return (
    <DockHeader
      title="Why did Total Revenue change from May to June?"
      switcher={{
        label: 'Conversations about this app',
        items: [
          {
            label: 'Why did Total Revenue change from May to June?',
            heading: 'Recent in this app',
          },
          { label: 'Payroll postings for November' },
        ],
      }}
      onNew={() => undefined}
      placements={{
        current,
        canDockRight: false,
        rightReason: 'Needs a wider window, or the app gets too narrow to read',
        onPlace: setCurrent,
      }}
      more={[{ label: 'Open in full chat', href: '#' }, { label: 'Archive this conversation' }]}
      onHide={() => undefined}
    />
  )
}

export const HeaderAtTheBottom: Story = { render: () => <Placed start="bottom" /> }

export const HeaderFloating: Story = { render: () => <Placed start="float" /> }

export const HeaderOnAPhone: Story = {
  args: { backTo: 'Finance Overview', onNew: () => undefined },
}

export const Launcher: Story = {
  render: () => (
    <DockLauncher askLabel="Ask Agnes about Finance Overview" onAsk={() => undefined} />
  ),
}

export const LauncherWaiting: Story = {
  render: () => (
    <DockLauncher
      askLabel="Ask something new…"
      onAsk={() => undefined}
      resume={{
        title: 'Flag ACME-US as not ready',
        waiting: 'Needs your OK',
        onOpen: () => undefined,
      }}
    />
  ),
}

function Seam() {
  const [value, setValue] = useState(45)
  return (
    <div style={{ height: 240, display: 'flex', flexDirection: 'column' }}>
      <div style={{ flex: `${100 - value} 1 0%` }}>The app</div>
      <DockSeam
        orientation="horizontal"
        label="Resize the conversation"
        value={value}
        min={20}
        max={80}
        step={5}
        measure={() => value}
        onChange={setValue}
        className="agnes-dock-seam--overlap"
      />
      <div className="tw:border-t tw:border-border" style={{ flex: `${value} 1 0%` }}>
        The conversation ({value}%)
      </div>
    </div>
  )
}

export const ResizeSeam: Story = { render: () => <Seam /> }

export const FloatingWindow: Story = {
  render: () => (
    <div style={{ position: 'relative', height: 560 }}>
      <DockWindow
        label="Agnes conversation window"
        box={null}
        area={() => ({ width: 900, height: 560 })}
        onBox={() => undefined}
      >
        <DockHeader
          title="Payroll postings for November"
          onHide={() => undefined}
          placements={null}
        />
      </DockWindow>
    </div>
  ),
}
