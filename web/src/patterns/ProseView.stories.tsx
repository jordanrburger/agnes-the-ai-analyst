import type { Meta, StoryObj } from '@storybook/react-vite'
import { StateView } from './StateView'
import { ApiError } from '../api/errors'
import { DetailPage } from './DetailPage'
import { FactList } from './FactList'
import {
  ProseBlock,
  ProseDocument,
  ProseHtml,
  ProseView,
  type ProseDocBlock,
  type ProseNav,
  type ServerSanitizedHtml as SanitizedHtml,
} from './ProseView'

interface Guide {
  title: string
  section: string
  markdown: string
}

const GUIDE: Guide = {
  title: 'Syncing data',
  section: 'Working with data',
  markdown: `## Pull the tables you need

Run the sync once, then again whenever the data changes.

1. Sign in with \`agnes login\`.
2. Pull what you are allowed to see:

   \`\`\`bash
   agnes pull
   \`\`\`

3. Query it locally with \`agnes query "SELECT 1"\`.

> [!NOTE]
> Tables marked remote are never downloaded; query them with \`agnes query --remote\`.

## What gets downloaded

| Mode | Where the data lives |
|---|---|
| local | on your laptop |
| remote | on the server |

### When a pull is skipped

A table whose checksum has not changed is not downloaded again.

> [!WARNING]
> A pull never deletes a local snapshot you created yourself.

## Troubleshooting

See [the documentation index](/documentation) for more.
`,
}

const NAV: ProseNav = {
  label: 'Documentation pages',
  groups: [
    {
      heading: 'Getting started',
      items: [
        { href: '/documentation/getting-started', label: 'Getting started' },
        { href: '/documentation/connect-your-tools', label: 'Connect your tools' },
      ],
    },
    {
      heading: 'Working with data',
      items: [
        { href: '/documentation/syncing-data', label: 'Syncing data', current: true },
        { href: '/documentation/finding-data', label: 'Finding data' },
      ],
    },
  ],
}

const meta = {
  title: 'Patterns/ProseView',
  component: ProseView<Guide>,
  args: {
    query: { data: GUIDE, isPending: false, isError: false },
    header: (guide: Guide) => ({
      eyebrow: guide.section,
      title: guide.title,
      back: { href: '/documentation', label: 'All documentation' },
    }),
    source: (guide: Guide) => guide.markdown,
    loading: <StateView state="loading" message="Loading…" />,
    failed: <StateView state="failed" message="Failed to load this page." />,
    notFound: <StateView state="not_found" message="This page does not exist." />,
  },
} satisfies Meta<typeof ProseView<Guide>>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const WithTableOfContents: Story = { args: { toc: true } }

export const Cards: Story = { args: { toc: true, layout: 'cards' } }

export const WithSiblingNavAndFooter: Story = {
  args: {
    toc: true,
    nav: () => NAV,
    footer: () => (
      <>
        Can't find what you need? Ask in <a href="/chat">chat</a> or{' '}
        <a href="/documentation">search all pages</a>.
      </>
    ),
  },
}

export const Loading: Story = {
  args: { query: { isPending: true, isError: false } },
}

export const NotFound: Story = {
  args: { query: { isPending: false, isError: true, error: new ApiError('missing', 404) } },
}

export const Failed: Story = {
  args: { query: { isPending: false, isError: true, error: new ApiError('boom', 500) } },
}

const README = `Pulls the tables a data package grants you and keeps them fresh.

## Usage

1. Install the plugin from the marketplace.
2. Run \`agnes pull\` in your workspace.

> [!NOTE]
> Remote tables are queried on the server and never downloaded.

\`\`\`bash
agnes pull --quiet
\`\`\`
`

export const ProseBlockInDetailSection: Story = {
  render: () => (
    <DetailPage<{ name: string; readme: string }>
      query={{ data: { name: 'agnes-sync', readme: README }, isPending: false, isError: false }}
      header={(item) => ({ eyebrow: 'Plugin', title: item.name })}
      sections={(item) => [
        { id: 'readme', title: 'README', body: <ProseBlock source={item.readme} /> },
      ]}
      aside={() => [
        {
          id: 'facts',
          title: 'Details',
          body: (
            <FactList
              facts={[
                { label: 'Version', value: '1.4.0' },
                { label: 'Owner', value: 'Data team' },
              ]}
            />
          ),
        },
      ]}
      loading={<StateView state="loading" message="Loading…" />}
      notFound={<StateView state="not_found" message="This plugin does not exist." />}
    />
  ),
}

const NEWS_HTML = `<h2>Faster pulls</h2>
<p><code>agnes pull</code> now skips tables whose checksum has not changed.</p>
<div class="callout callout-info"><p>Remote tables are still queried on the server.</p></div>
<table><thead><tr><th>Mode</th><th>Where</th></tr></thead><tbody><tr><td>local</td><td>laptop</td></tr></tbody></table>` as SanitizedHtml

export const ServerSanitizedHtml: Story = {
  args: {
    source: undefined,
    html: () => NEWS_HTML,
  },
}

function sketch(width: number, height: number) {
  const svg =
    `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}">` +
    `<rect width="100%" height="100%" fill="#eaf1fa" stroke="#2878c8" stroke-width="6"/></svg>`
  return 'data:image/svg+xml,' + encodeURIComponent(svg)
}

const DOC_BLOCKS: ProseDocBlock[] = [
  {
    kind: 'prose',
    id: 'overview',
    source: '## Overview\n\nWhat this area does, in one paragraph.',
  },
  {
    kind: 'capabilities',
    id: 'capabilities',
    title: 'Capabilities',
    items: [
      {
        title: 'Ask questions',
        text: 'Query governed data in plain language.',
        requires: 'Requires a connected data source',
        status: { label: 'Available', tone: 'success' },
      },
      {
        title: 'Publish artifacts',
        text: 'Share a page at a stable link.',
        status: { label: 'Not enabled', tone: 'neutral' },
      },
      {
        title: 'Payments',
        text: 'Let agents pay for tools.',
        requires: 'Requires admin approval',
        status: { label: 'Needs setup', tone: 'warn' },
      },
    ],
  },
  {
    kind: 'screenshot',
    src: sketch(1280, 720),
    alt: 'Dashboard overview',
    width: 1280,
    height: 720,
    caption: 'The dashboard after the first sync.',
  },
  { kind: 'divider', label: 'Below: for builders' },
  {
    kind: 'diagram',
    caption: 'How a request flows.',
    source: 'flowchart LR\n  A[Client] --> B[API] --> C[Worker] --> D[(Postgres)] --> E[Report]',
  },
  { kind: 'prose', id: 'internals', source: '## Internals\n\nBuilder-level detail.' },
]

export const TypedBlocks: Story = {
  args: {
    source: undefined,
    blocks: () => DOC_BLOCKS,
    toc: true,
  },
}

export const ProseDocumentInDetailSection: Story = {
  render: () => <ProseDocument blocks={DOC_BLOCKS} toc />,
}

export const ProseHtmlInDetailSection: Story = {
  render: () => <ProseHtml html={NEWS_HTML} />,
}

export const ProseHtmlInline: Story = {
  render: () => (
    <span>
      Added:{' '}
      <ProseHtml
        inline
        html={'<p>Faster <code>agnes pull</code> on large stacks</p>' as SanitizedHtml}
      />
    </span>
  ),
}
