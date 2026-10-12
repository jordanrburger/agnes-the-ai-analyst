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
    const compare = await canvas.findByRole('button', { name: 'Compare with default' })
    await userEvent.click(compare)
    await expect(canvas.getByRole('button', { name: 'Hide changes' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    await userEvent.click(canvas.getByRole('button', { name: 'Preview' }))
    await expect(args.onPreview).toHaveBeenCalledWith(EDITED_PROMPT)
  },
}
