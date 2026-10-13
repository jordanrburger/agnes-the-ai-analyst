import type { Meta, StoryObj } from '@storybook/react-vite'
import { UrlTabs, type UrlTab } from './UrlTabs'

const TOOLS: UrlTab[] = [
  {
    id: 'claude-code',
    title: 'Claude Code',
    content: <p>Run one command in a terminal to add the connector.</p>,
  },
  {
    id: 'cursor',
    title: 'Cursor',
    content: <p>Add the server to .cursor/mcp.json and sign in from Settings → MCP.</p>,
  },
  {
    id: 'vscode',
    title: 'VS Code',
    content: <p>Open the command palette and run MCP: Add Server.</p>,
  },
]

const meta = {
  title: 'Patterns/UrlTabs',
  component: UrlTabs,
  args: { label: 'Tool', tabs: TOOLS, source: { param: 'tool' } },
} satisfies Meta<typeof UrlTabs>

export default meta
type Story = StoryObj<typeof meta>

export const QueryParam: Story = {}

export const Hash: Story = {
  args: {
    label: 'Mode',
    source: { hash: true },
    tabs: [
      { id: 'mcp', title: 'Connect your AI tool', content: <p>Copy the connector URL.</p> },
      { id: 'cli', title: 'Terminal & data', content: <p>Install the CLI in three steps.</p> },
    ],
  },
}

export const WithDefault: Story = {
  args: { defaultTab: 'vscode' },
}
