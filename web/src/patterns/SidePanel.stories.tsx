import { Button, Switch } from '@keboola/design'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState, type ComponentProps } from 'react'
import { expect, fn, userEvent, within } from 'storybook/test'
import { dialogDocs, samplePackage } from './fixtures/dialogs'
import { PaneHostContext } from './PaneHost'
import { KindTile } from './KindTile'
import { SidePanel, SidePanelSection } from './SidePanel'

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

function StackedPanels(args: ComponentProps<typeof SidePanel>) {
  const [open, setOpen] = useState(false)
  const [tableOpen, setTableOpen] = useState(false)
  return (
    <>
      <Button onClick={() => setOpen(true)}>Open panel</Button>
      <SidePanel {...args} open={open} onOpenChange={setOpen} size="wide">
        <div className="tw:flex tw:flex-col tw:items-start tw:gap-3">
          {args.children}
          <Button variant="secondary" onClick={() => setTableOpen(true)}>
            Open table details
          </Button>
        </div>
      </SidePanel>
      <SidePanel
        open={tableOpen}
        onOpenChange={setTableOpen}
        title="Table details"
        bar={{ menu: [{ label: 'View columns' }] }}
      >
        {samplePackage.tables[0]}
      </SidePanel>
    </>
  )
}

export const StackedWithFocusedBarButton: Story = {
  render: (args) => <StackedPanels {...args} />,
  play: async ({ canvasElement }) => {
    await userEvent.click(within(canvasElement).getByRole('button', { name: 'Open panel' }))
    const body = within(canvasElement.ownerDocument.body)
    await userEvent.click(await body.findByRole('button', { name: 'Open table details' }))
    const panel = await body.findByRole('dialog', { name: 'Table details' })
    await expect(panel).toHaveFocus()
    await userEvent.tab()
    await expect(within(panel).getByRole('button', { name: 'More actions' })).toHaveFocus()
    await expect(await body.findByRole('tooltip', { name: 'More actions' })).toBeVisible()
  },
}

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

const ITEMS = ['Read the new issues', 'Mark the real problems', 'Approve the reply']

function ModelessDemo() {
  const [element, setElement] = useState<HTMLElement | null>(null)
  const [picked, setPicked] = useState<string | null>(ITEMS[0] ?? null)
  return (
    <PaneHostContext.Provider value={{ element }}>
      <div
        ref={setElement}
        style={{
          position: 'relative',
          width: 960,
          height: 420,
          overflow: 'hidden',
          border: '1px solid var(--ds-border)',
        }}
      >
        <div className="tw:flex tw:flex-col tw:items-start tw:gap-2 tw:p-4">
          {ITEMS.map((item) => (
            <Button key={item} variant="secondary" onClick={() => setPicked(item)}>
              {item}
            </Button>
          ))}
        </div>
        {element && (
          <SidePanel
            modeless
            size="narrow"
            open={picked !== null}
            onOpenChange={(next) => {
              if (!next) setPicked(null)
            }}
            title={picked ?? ''}
            subtitle="A step of the workflow"
            closeLabel="Close the step"
            bar={{
              buttons: (
                <Button variant="secondary" size="small">
                  Ask the designer
                </Button>
              ),
            }}
          >
            <div className="tw:flex tw:flex-col tw:gap-3">
              {Array.from({ length: 14 }, (_, i) => (
                <p key={i} className="tw:m-0">
                  Field {i + 1} of the step. The panel scrolls on its own.
                </p>
              ))}
            </div>
          </SidePanel>
        )}
      </div>
    </PaneHostContext.Provider>
  )
}

export const ModelessOverAPane: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'Modeless, over the pane it edits: no scrim, so the items beside it stay usable. A click on another item switches the panel without closing it, it never asks about unsaved changes, and Escape closes it only from inside the panel or its pane. The workflow diagram editor uses it so the diagram keeps its full width.',
      },
    },
  },
  render: () => <ModelessDemo />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(await canvas.findByRole('dialog', { name: ITEMS[0] })).toBeVisible()
    await expect(canvasElement.querySelector('[data-pane-scrim]')).toBeNull()
    await userEvent.click(canvas.getByRole('button', { name: ITEMS[1] }))
    await expect(await canvas.findByRole('dialog', { name: ITEMS[1] })).toBeVisible()
    await userEvent.click(canvas.getByRole('button', { name: 'Close the step' }))
    await expect(canvas.queryByRole('dialog')).toBeNull()
  },
}

function DockedDemo({ initialOpen = true }: { initialOpen?: boolean }) {
  const [open, setOpen] = useState(initialOpen)
  const [tab, setTab] = useState('runs')
  const panel = (
    <SidePanel
      open={open}
      onOpenChange={setOpen}
      docked
      title="Monthly close checker"
      closeLabel="Close agent panel"
      tabs={{
        value: tab,
        onChange: setTab,
        items: [
          { value: 'runs', label: 'Runs', flag: 'Needs your attention' },
          { value: 'files', label: 'Files' },
          { value: 'about', label: 'About' },
        ],
      }}
    >
      {Array.from({ length: 30 }, (_, i) => (
        <p key={i}>{`${tab}: line ${i + 1}`}</p>
      ))}
    </SidePanel>
  )
  return (
    <div style={{ display: 'flex', height: 420, border: '1px solid var(--ds-border)' }}>
      <div style={{ flex: 1, padding: 16 }}>
        <p>The conversation stays put while the panel is open.</p>
        {!open && <Button onClick={() => setOpen(true)}>Open panel</Button>}
      </div>
      <div style={{ flex: '0 0 380px', borderLeft: '1px solid var(--ds-border)' }}>{panel}</div>
    </div>
  )
}

export const Docked: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'Docked: the panel sits beside the content in the page\u2019s aside slot. One header row holds the section tabs and Close, there is no title row (the title is the region\u2019s name), the header stays put and the body scrolls.',
      },
    },
  },
  render: () => <DockedDemo />,
}

export const DockedOnAPhone: Story = {
  parameters: {
    viewport: { defaultViewport: 'mobile1' },
    docs: {
      description: {
        story:
          'On a phone the same props open the overlay sheet with the same one row: the tabs and Close stay pinned above the scrolling body. On a phone the sheet fills the width with square corners and no frame (`full-bleed-square-corners`); on a wider screen it keeps its rounded inner corners.',
      },
    },
  },
  render: function Render() {
    const [open, setOpen] = useState(false)
    const [tab, setTab] = useState('runs')
    return (
      <>
        <Button onClick={() => setOpen(true)}>Open panel</Button>
        <SidePanel
          open={open}
          onOpenChange={setOpen}
          docked
          title="Monthly close checker"
          tabs={{
            value: tab,
            onChange: setTab,
            items: [
              { value: 'runs', label: 'Runs' },
              { value: 'about', label: 'About' },
            ],
          }}
        >
          <p>{tab}</p>
        </SidePanel>
      </>
    )
  },
}

export const DockedWithActionBar: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'Docked beside a list: the header row holds an action bar and Close, the title block sits under it, the footer stays at the bottom and the body scrolls.',
      },
    },
  },
  render: (args) => (
    <div style={{ display: 'flex', height: 420, border: '1px solid var(--ds-border)' }}>
      <p style={{ flex: 1, margin: 0, padding: 16 }}>The list</p>
      <aside style={{ flex: '0 0 400px', padding: 16, borderLeft: '1px solid var(--ds-border)' }}>
        <SidePanel
          {...args}
          open
          docked
          lead={<KindTile kind="data" size={40} />}
          bar={{
            buttons: <Button size="small">Share</Button>,
            menu: [{ label: 'Archive', onSelect: () => undefined }],
            fullPage: { href: '#full', label: 'Open full page' },
          }}
          footer={<Button variant="primary">Open</Button>}
        >
          <SidePanelSection
            title="Agents use it"
            description="Turn off to remove it from your agents."
            end={<Switch checked aria-label="Agents use it" />}
          />
        </SidePanel>
      </aside>
    </div>
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(canvas.queryByRole('dialog')).toBeNull()
    await expect(canvas.getByRole('heading', { name: samplePackage.name })).toBeVisible()
    await expect(canvas.getByRole('region', { name: 'Agents use it' })).toBeVisible()
    await expect(canvas.getByRole('link', { name: 'Open full page' })).toBeVisible()
  },
}

export const DockedFill: Story = {
  parameters: {
    docs: {
      description: {
        story:
          '`fill`: the body is a column that never scrolls itself. A child with flex 1 and min-height 0 takes the free height and scrolls inside, while the last child stays pinned to the bottom (a chat with its composer).',
      },
    },
  },
  render: () => (
    <div style={{ display: 'flex', height: 420, border: '1px solid var(--ds-border)' }}>
      <div style={{ flex: '0 0 380px', borderLeft: '1px solid var(--ds-border)' }}>
        <SidePanel open docked fill onOpenChange={() => {}} title="Ask Agnes">
          <div style={{ display: 'flex', flexDirection: 'column', flex: '1 1 auto', minHeight: 0 }}>
            <div style={{ flex: '1 1 0', minHeight: 0, overflowY: 'auto' }}>
              {Array.from({ length: 30 }, (_, i) => (
                <p key={i}>{`Message ${i + 1}`}</p>
              ))}
            </div>
            <div style={{ flex: 'none', paddingBottom: 12 }}>
              <input aria-label="Message" style={{ width: '100%' }} />
            </div>
          </div>
        </SidePanel>
      </div>
    </div>
  ),
}

export const DockedFillShort: Story = {
  parameters: {
    docs: {
      description: {
        story:
          'A short panel: the block above the pinned footer scrolls on its own, so the footer stays on screen.',
      },
    },
  },
  render: () => (
    <div style={{ display: 'flex', height: 280, border: '1px solid var(--ds-border)' }}>
      <div style={{ flex: '0 0 380px', borderLeft: '1px solid var(--ds-border)' }}>
        <SidePanel open docked fill onOpenChange={() => {}} title="Ask Agnes">
          <div style={{ display: 'flex', flexDirection: 'column', flex: '1 1 auto', minHeight: 0 }}>
            <div style={{ flex: '1 1 0', minHeight: 0, overflowY: 'auto' }}>
              <p>Message 1</p>
            </div>
            <div style={{ flex: '0 1 auto', minHeight: 0, overflowY: 'auto' }}>
              {Array.from({ length: 12 }, (_, i) => (
                <p key={i}>{`Chip row ${i + 1}`}</p>
              ))}
            </div>
            <div style={{ flex: 'none', paddingBottom: 12 }}>
              <input aria-label="Message" style={{ width: '100%' }} />
            </div>
          </div>
        </SidePanel>
      </div>
    </div>
  ),
}
