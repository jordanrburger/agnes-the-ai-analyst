import { Button } from '@keboola/design'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState, type ComponentProps } from 'react'
import { expect, fn, userEvent, within } from 'storybook/test'
import { dialogDocs, samplePackage } from './fixtures/dialogs'
import { PaneHostContext } from './PaneHost'
import { SidePanel } from './SidePanel'

const meta = {
  title: 'Patterns/SidePanel',
  component: SidePanel,
  parameters: { ...dialogDocs, docs: { story: { inline: false, iframeHeight: 560 } } },
  args: {
    open: false,
    onOpenChange: fn(),
    title: samplePackage.name,
    subtitle: `Owned by ${samplePackage.owner}`,
    children: (
      <ul className="tw:m-0 tw:pl-5">
        {samplePackage.tables.map((table) => (
          <li key={table}>{table}</li>
        ))}
      </ul>
    ),
  },
  render: function Render(args) {
    const [open, setOpen] = useState(args.open)
    return (
      <>
        <Button onClick={() => setOpen(true)}>Open panel</Button>
        <SidePanel
          {...args}
          open={open}
          onOpenChange={(next) => {
            setOpen(next)
            args.onOpenChange(next)
          }}
        />
      </>
    )
  },
  play: async ({ canvasElement }) => {
    await userEvent.click(within(canvasElement).getByRole('button', { name: 'Open panel' }))
    await expect(
      await within(document.body).findByRole('dialog', { name: samplePackage.name }),
    ).toBeVisible()
  },
} satisfies Meta<typeof SidePanel>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const WithFooter: Story = {
  args: {
    footer: (
      <>
        <Button variant="secondary">Edit</Button>
        <Button variant="danger">Delete</Button>
      </>
    ),
  },
}

export const LongContent: Story = {
  args: {
    title: 'Marketing analytics',
    subtitle: 'Owned by john.smith@example.com',
    children: (
      <div className="tw:flex tw:flex-col tw:gap-3">
        {Array.from({ length: 24 }, (_, i) => (
          <p key={i} className="tw:m-0">
            campaign_events_{String(i + 1).padStart(2, '0')}: daily rollup of channel spend and
            conversions.
          </p>
        ))}
      </div>
    ),
  },
}

function HostedInPane(args: ComponentProps<typeof SidePanel>) {
  const [element, setElement] = useState<HTMLElement | null>(null)
  return (
    <div
      style={{
        position: 'relative',
        width: 960,
        height: 360,
        border: '1px solid var(--ds-border)',
      }}
    >
      <p style={{ margin: 16 }}>The Inbox pane's page</p>
      <PaneHostContext.Provider value={{ element }}>
        <SidePanel {...args} open onOpenChange={args.onOpenChange} />
      </PaneHostContext.Provider>
      <div
        ref={setElement}
        style={{ position: 'absolute', inset: 0, pointerEvents: 'none', zIndex: 2 }}
      />
    </div>
  )
}

export const HostedInAPane: Story = {
  render: (args) => <HostedInPane {...args} />,
  play: async ({ canvasElement }) => {
    await expect(
      await within(canvasElement).findByRole('dialog', { name: samplePackage.name }),
    ).toBeVisible()
    await expect(within(canvasElement).getByRole('button', { name: 'Close' })).toBeVisible()
    await expect(canvasElement.querySelector('[data-pane-scrim]')).not.toBeNull()
  },
}
