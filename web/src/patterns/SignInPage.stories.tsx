import type { Meta, StoryObj } from '@storybook/react-vite'
import { Button } from '@keboola/design'
import { SignInBackLink, SignInDivider, SignInNote, SignInPage } from './SignInPage'

const meta = {
  title: 'Archetypes/SignInPage',
  component: SignInPage,
  parameters: { layout: 'fullscreen' },
  args: {
    title: 'Good afternoon',
    description: 'Sign in to continue to Agnes.',
    footnote: 'Need access? Ask your Agnes administrator.',
  },
} satisfies Meta<typeof SignInPage>

export default meta
type Story = StoryObj<typeof meta>

export const Providers: Story = {
  args: {
    children: (
      <>
        <Button block size="large" variant="primary">
          Continue with Google
        </Button>
        <Button block size="large" variant="primary">
          Continue with Microsoft
        </Button>
        <SignInDivider />
        <Button block size="large" variant="secondary">
          Use email and password
        </Button>
      </>
    ),
  },
}

export const WithError: Story = {
  args: {
    ...Providers.args,
    error:
      "Your Google account isn't a member of any group permitted to use this Agnes instance. Ask your Agnes administrator to grant you access.",
  },
}

export const Finished: Story = {
  args: {
    title: 'Check your email',
    description: 'If an account exists for that email, a password-reset link has been sent.',
    footnote: undefined,
    children: (
      <>
        <SignInNote>Don't see it? Check your spam folder.</SignInNote>
        <SignInBackLink href="/login/password">Back to sign in</SignInBackLink>
      </>
    ),
  },
}

export const Loading: Story = {
  args: { loading: true },
}
