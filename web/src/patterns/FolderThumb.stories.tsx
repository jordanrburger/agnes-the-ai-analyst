import type { Meta, StoryObj } from '@storybook/react-vite'
import { FolderThumb } from './FolderThumb'

const meta = {
  title: 'Patterns/FolderThumb',
  component: FolderThumb,
  parameters: {
    docs: {
      description: {
        component:
          'The thumbnail of a Space in the Artifacts grid: a small glass-fronted folder with one sheet per artifact (up to three) and the artifact count on its front.',
      },
    },
  },
  decorators: [(Story) => <div style={{ width: 112, height: 128 }}>{Story()}</div>],
} satisfies Meta<typeof FolderThumb>

export default meta
type Story = StoryObj<typeof meta>

export const ThreeArtifacts: Story = { args: { label: '3 artifacts', sheets: 3 } }
export const OneArtifact: Story = { args: { label: '1 artifact', sheets: 1 } }
export const Empty: Story = { args: { label: 'Empty', sheets: 0 } }
