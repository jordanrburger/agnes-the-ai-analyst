import { Button } from '@keboola/design'
import { CircleSmallIcon } from '@keboola/design/icons'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { ArtifactFrame } from './ArtifactFrame'

const doc = `<!doctype html><html><body style="font-family:system-ui;margin:40px;color:#1f2937">
<h1>Q3 revenue review</h1><p>Subscription revenue $5.06M, up 3.7% on Q2.</p>
<p>EMEA down 5.4% on a weaker euro and one large churned account.</p></body></html>`

const meta = {
  title: 'Patterns/ArtifactFrame',
  component: ArtifactFrame,
  args: {
    title: 'Q3 revenue review',
    seed: 'q3-revenue',
    loadKey: 'v3',
    openHref: 'https://example.com/p/q3',
    style: { height: 420 },
    load: (): Promise<string | null> =>
      Promise.resolve(`data:text/html;charset=utf-8,${encodeURIComponent(doc)}`),
  },
} satisfies Meta<typeof ArtifactFrame>

export default meta
type Story = StoryObj<typeof meta>

export const Ready: Story = {}

export const Loading: Story = {
  args: { load: () => new Promise<string | null>(() => undefined) },
}

export const Prepared: Story = {
  args: {
    load: () => Promise.resolve(null),
    prepared: {
      adopt: (slot: HTMLElement) => {
        const shown = slot.querySelector('iframe')
        if (shown) return shown
        const frame = document.createElement('iframe')
        frame.className = 'artifact-frame__doc'
        frame.setAttribute('data-shown', '')
        frame.setAttribute('sandbox', 'allow-scripts')
        frame.srcdoc = doc
        slot.append(frame)
        return frame
      },
      src: () => null,
    },
  },
}

export const CouldNotLoad: Story = {
  args: { load: () => Promise.resolve(null) },
}

const noAccessDoc = `<script>parent.postMessage({ type: 'agnes-artifact-embed-gate', reason: 'no_access' }, '*')</script>`

export const NoAccess: Story = {
  args: {
    accessHref: '/artifacts-access?share=q3',
    load: () => Promise.resolve(`data:text/html;charset=utf-8,${encodeURIComponent(noAccessDoc)}`),
  },
}

export const WithOverlay: Story = {
  args: {
    overlay: [92, 124].map((top) => (
      <div
        key={top}
        className="tw:pointer-events-auto tw:absolute"
        style={{ top, left: 'calc(100% - 40px)' }}
      >
        <Button variant="invisible" size="icon-xs" aria-label="Source of this sentence">
          <CircleSmallIcon aria-hidden fill="currentColor" className="tw:text-muted-foreground" />
        </Button>
      </div>
    )),
  },
}
