import type { Meta, StoryObj } from '@storybook/react-vite'
import { expect, fn, userEvent, within } from 'storybook/test'
import { FormPage, type FormValues } from './FormPage'

const DEFAULT_PROMPT = `# {{ instance.name }} workspace

Answer data questions with \`agnes query\`.
Look a metric up with \`agnes catalog --metrics\` before computing it.`

const EDITED_PROMPT = `# {{ instance.name }} workspace

Answer data questions with \`agnes query\`.
Look a metric up with \`agnes catalog --metrics\` before computing it.
Never share raw customer rows outside the workspace.`

interface PromptEditorProps {
  content: string
  onSave: (values: FormValues) => Promise<void>
  onPreview: (content: string) => Promise<void>
}

function PromptEditor({ content, onSave, onPreview }: PromptEditorProps) {
  return (
    <FormPage
      query={{ data: { content }, isPending: false, isError: false }}
      header={() => ({ eyebrow: 'Agent experience', title: 'Prompts' })}
      sections={(data) => [
        {
          id: 'workspace',
          title: 'Workspace prompt',
          description: 'The CLAUDE.md seeded into each analyst workspace.',
          fields: [
            {
              kind: 'code',
              name: 'content',
              label: 'Prompt',
              required: true,
              compareTo: DEFAULT_PROMPT,
              compareLabel: 'Compare with default',
              tools: [{ label: 'Preview', run: onPreview }],
            },
          ],
          values: { content: data.content },
          submitConfirm: {
            title: 'Save this override?',
            body: 'Every analyst gets it from now on.',
            label: 'Save',
          },
          onSubmit: onSave,
        },
      ]}
      loading="Loading prompts…"
    />
  )
}

const meta = {
  title: 'Patterns/CodeField',
  component: PromptEditor,
  parameters: { chrome: 'admin' },
  args: {
    content: EDITED_PROMPT,
    onSave: fn(() => Promise.resolve()),
    onPreview: fn(() => Promise.resolve()),
  },
} satisfies Meta<typeof PromptEditor>

export default meta
type Story = StoryObj<typeof meta>

export const Edited: Story = {}

export const AtDefault: Story = {
  args: { content: DEFAULT_PROMPT },
}

export const ComparingWithDefault: Story = {
  play: async ({ canvasElement, args }) => {
    const canvas = within(canvasElement)
    await userEvent.click(await canvas.findByRole('button', { name: 'Compare with default' }))
    const editor = await canvas.findByRole('textbox')
    await userEvent.click(editor)
    await userEvent.keyboard('{Control>}{End}{/Control}{Enter}Escalate anything unclear.')
    await userEvent.click(canvas.getByRole('button', { name: 'Preview' }))
    await expect(args.onPreview).toHaveBeenCalledWith(
      `${EDITED_PROMPT}\nEscalate anything unclear.`,
    )
  },
}

function QueryEditor({ onSave }: { onSave: (values: FormValues) => Promise<void> }) {
  return (
    <FormPage
      query={{ data: { sql: '' }, isPending: false, isError: false }}
      header={() => ({ eyebrow: 'Workflow', title: 'Read the stock' })}
      sections={(data) => [
        {
          id: 'query',
          title: 'Run a fixed query',
          fields: [
            {
              kind: 'code',
              name: 'sql',
              label: 'SQL',
              mode: 'text/x-sql',
              tools: [
                {
                  label: 'Insert a table…',
                  run: async (sql) => `${sql.trim() || 'SELECT *\nFROM'} "ax_stock"`,
                },
              ],
            },
          ],
          values: { sql: data.sql },
          onSubmit: onSave,
        },
      ]}
      loading="Loading the query…"
    />
  )
}

export const ToolWritesTheText: StoryObj<typeof QueryEditor> = {
  render: (args) => <QueryEditor {...args} />,
  args: { onSave: fn(() => Promise.resolve()) },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(await canvas.findByRole('button', { name: 'Insert a table…' }))
    await expect(await canvas.findByText(/"ax_stock"/)).toBeInTheDocument()
  },
}
