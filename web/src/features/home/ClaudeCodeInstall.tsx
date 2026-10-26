import { AppLink } from '../../patterns/AppLink'
import { Code, OsCommand } from './parts'

export function ClaudeCodeInstall() {
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <OsCommand
        unix="curl -fsSL https://claude.ai/install.sh | bash"
        windows="irm https://claude.ai/install.ps1 | iex"
      />
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Once it finishes, verify with <Code>claude --version</Code>, then sign in with{' '}
        <Code>claude</Code> (one-time OAuth in your browser) — type <Code>/exit</Code> when you're
        signed in to come back to the terminal. See <em>command not found</em>? Close and reopen the
        terminal, then try again — the installer can't refresh an already-open window. Don't have a
        Claude license yet?{' '}
        <AppLink href="/setup-advanced#claude-plan">Here's how to get one</AppLink> (Pro / Max 5× /
        Max 20× / Enterprise — Enterprise is the option for Finance and Legal).
      </p>
    </div>
  )
}
