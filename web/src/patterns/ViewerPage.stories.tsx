import { Button } from '@keboola/design'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { ArtifactCover } from './ArtifactCover'
import { KindTile } from './KindTile'
import { Note } from './Note'
import { StatusMark } from './StatusMark'
import { ContentsTree } from './ContentsTree'
import { ViewerLeadPanel, ViewerPage } from './ViewerPage'

const doc = { title: 'Q3 revenue review' }
const ready = { isPending: false, isError: false, error: null, data: doc } as const

function Demo({
  startPanel = null,
  contents = false,
  restarting = false,
}: {
  startPanel?: string | null
  contents?: boolean
  restarting?: boolean
}) {
  const [panel, setPanel] = useState<string | null>(startPanel)
  const [presenting, setPresenting] = useState(false)
  const [leadOpen, setLeadOpen] = useState(contents)
  return (
    <div style={{ height: 640, ['--viewer-page-height' as string]: '640px' }}>
      <ViewerPage
        query={ready}
        loading="Loading artifact…"
        notFound="This artifact no longer exists."
        panel={panel}
        onPanelChange={setPanel}
        presenting={presenting}
        onPresentingChange={setPresenting}
        bar={(d) => ({
          back: { href: '/artifacts', label: 'Back to Artifacts' },
          lead: <KindTile kind="page" size={28} />,
          title: d.title,
          marks: <StatusMark tone="draft" />,
          secondaryAction: <Button variant="secondary">Ask Agnes</Button>,
          present: true,
          primaryAction: <Button>Share</Button>,
          menu: [
            { label: 'Open in new tab', href: '#', external: true },
            { label: 'Settings…', onSelect: () => undefined, separator: true },
            { label: 'Move to trash', onSelect: () => undefined, danger: true },
          ],
        })}
        banners={() => (
          <Note tone="neutral" heading="Since you last looked">
            v3 added EMEA at Q2 exchange rates.
          </Note>
        )}
        status={() =>
          restarting ? (
            <Note tone="neutral" heading="Agnes is restarting.">
              You can keep typing. Wait to send until this goes away.
            </Note>
          ) : null
        }
        leading={() =>
          contents
            ? {
                label: 'Contents',
                body: (
                  <ContentsTree
                    label="Contents"
                    items={[
                      {
                        id: 'doc',
                        label: 'Q3 revenue review for the board, with regional detail',
                        current: true,
                        onPath: true,
                        children: [
                          { id: 'p1', label: 'EMEA notes', href: '#' },
                          { id: 'p2', label: 'Appendix', href: '#' },
                        ],
                      },
                    ]}
                    link={{ label: 'Open map', onSelect: () => undefined }}
                  />
                ),
              }
            : null
        }
        leadingOpen={leadOpen}
        onLeadingChange={setLeadOpen}
        canvas={(d) => <ArtifactCover title={d.title} kind="page" seed={d.title} />}
        panels={() => [
          {
            value: 'comments',
            label: 'Comments',
            count: 2,
            body: <p>Two open comments.</p>,
          },
          {
            value: 'versions',
            label: 'Versions',
            body: <p>v3, v2, v1.</p>,
          },
          {
            value: 'details',
            label: 'Details',
            body: <p>Summary, related, about.</p>,
          },
        ]}
      />
    </div>
  )
}

const meta = {
  title: 'Archetypes/ViewerPage',
  component: ViewerPage,
  render: () => <Demo />,
  parameters: { layout: 'fullscreen' },
  args: {
    query: ready,
    bar: () => ({ back: { href: '/', label: 'Back' }, title: doc.title }),
    canvas: () => null,
    panel: null,
    onPanelChange: () => undefined,
    loading: 'Loading…',
    notFound: 'Not found',
  },
} satisfies Meta<typeof ViewerPage>

export default meta
type Story = StoryObj<typeof meta>

export const FullCanvas: Story = {}

export const WithPanel: Story = { render: () => <Demo startPanel="comments" /> }

export const ResizableContentsAndPanel: Story = {
  render: () => <Demo contents startPanel="comments" />,
}

export const RestartingNotice: Story = { render: () => <Demo restarting /> }

export const LeadPanelInAnEditor: Story = {
  render: () => (
    <div style={{ display: 'flex', height: 420 }}>
      <ViewerLeadPanel label="Contents" onClose={() => undefined}>
        <ContentsTree
          label="Contents"
          items={[
            {
              id: 'doc',
              label: 'Finance handbook',
              onPath: true,
              onSelect: () => undefined,
              children: [
                { id: 'p1', label: 'Travel rules', current: true },
                { id: 'p2', label: 'Expense policy', changed: true, onSelect: () => undefined },
              ],
            },
          ]}
          footer={
            <Button variant="secondary" size="small">
              New page
            </Button>
          }
        />
      </ViewerLeadPanel>
      <div style={{ flex: 1, padding: 24 }}>The page being edited</div>
    </div>
  ),
}
