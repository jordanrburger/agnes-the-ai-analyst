import { AppLink } from '../../patterns/AppLink'
import type { ReactNode } from 'react'
import { CodeBlock, CopyValue } from '../../patterns'
import type { DetailSection } from '../../patterns/DetailPage'
import type { SetupInstall } from './api'

const STACK = 'tw:flex tw:flex-col tw:gap-3'
const LABEL = 'tw:text-xs tw:font-semibold tw:uppercase tw:tracking-wide tw:text-muted-foreground'
const PATH_EXPORT = 'export PATH="$HOME/.local/bin:$PATH"'

function Stack({ children }: { children: ReactNode }) {
  return <div className={STACK}>{children}</div>
}

function InstallCommands({ setup, brand }: { setup: SetupInstall; brand: string }) {
  return (
    <>
      <CopyValue
        label="Install command"
        value={`curl -fsSL ${setup.server_url}/cli/install.sh | bash`}
      />
      <p>
        Already use {brand} for another instance? Install into a separate CLI profile, so both
        instances keep working:
      </p>
      <CopyValue
        label="Install into a separate profile"
        value={`curl -fsSL ${setup.server_url}/cli/install.sh | AGNES_PROFILE=${setup.cli_profile_name} bash`}
      />
      <p>
        Then run commands for this instance as{' '}
        <code>agnes --profile {setup.cli_profile_name} &lt;command&gt;</code>.
      </p>
      <p>
        If <code>agnes</code> is not found in a new shell, add <code>~/.local/bin</code> to your{' '}
        <code>PATH</code>:
      </p>
      <CopyValue label="Add ~/.local/bin to PATH" value={PATH_EXPORT} />
      <p>
        Add that line to your <code>~/.bashrc</code> or <code>~/.zshrc</code> for persistence.
      </p>
    </>
  )
}

function signedInQuickInstall(setup: SetupInstall, brand: string, script: string): DetailSection[] {
  return [
    {
      id: 'quick-install',
      title: 'Step 1 — Quick install',
      body: (
        <Stack>
          <p>
            One click copies the setup script to your clipboard. Paste the result into Claude Code
            to finish. The script reads your login token from <code>~/.agnes/token</code> and this
            page doesn't create it — save one from step 1 of{' '}
            <AppLink href="/home#cli">the install guide</AppLink> first. That step stays available
            whether or not you have onboarded already, so it is also the way to set up a second
            machine.
          </p>
          <CopyValue
            label="Setup a new Claude Code"
            obtain={() => Promise.resolve(script)}
            copiedLabel="Copied! Paste into Claude Code"
            obtainFailedText="Setup failed: the setup script could not be prepared."
            copyFailedText="Your browser blocked the clipboard. Copy the setup script below and paste it into Claude Code."
            revealLabel="Show the setup script"
          />
          <p>No login token inside — safe to re-copy any time.</p>
        </Stack>
      ),
    },
    {
      id: 'setup-script',
      title: 'What Claude Code will receive',
      collapsible: 'closed',
      body: (
        <Stack>
          <p>
            Read-only preview — this is the exact text the button copies. Nothing is substituted at
            click time.
          </p>
          <CodeBlock code={script} label="Setup script" />
        </Stack>
      ),
    },
    {
      id: 'run-manually',
      title: 'Or run manually on a restricted environment',
      collapsible: 'closed',
      body: (
        <Stack>
          <InstallCommands setup={setup} brand={brand} />
        </Stack>
      ),
    },
  ]
}

function signedOutQuickInstall(setup: SetupInstall, brand: string): DetailSection[] {
  return [
    {
      id: 'quick-install',
      title: 'Step 1 — Quick install',
      body: (
        <Stack>
          <p>
            Run this in your terminal (Linux / macOS). The installer downloads the wheel and seeds{' '}
            <code>~/.config/agnes/config.yaml</code> with this server URL.
          </p>
          <p>
            Sign in to skip the manual steps — you'll get a one-click setup with a pre-configured
            token.
          </p>
          <InstallCommands setup={setup} brand={brand} />
        </Stack>
      ),
    },
  ]
}

function tokenSection(): DetailSection {
  return {
    id: 'token',
    title: 'Step 2 — Create a personal access token',
    body: (
      <Stack>
        <p>
          Tokens let the CLI, CI jobs, and Claude Code talk to the server without a browser session.
          For a normal Claude Code install you do not need this page: step 1 of{' '}
          <AppLink href="/home#cli">the install guide</AppLink> mints a token and saves it to{' '}
          <code>~/.agnes/token</code> in one click. Mint one by hand here when you want a second
          token for CI, or a shell-scoped one for the commands below.
        </p>
        <p>
          <AppLink href="/settings/api">
            Open Settings › API &amp; CLI <span aria-hidden="true">→</span>
          </AppLink>
        </p>
        <div className={LABEL}>After generating your token</div>
        <p>
          This exports it for the CURRENT shell only — useful for a one-off or a CI step, and not
          what the pasted install script reads (that one wants the <code>~/.agnes/token</code> file
          from step 1 of the install guide). Export it and verify the connection:
        </p>
        <CopyValue label="Export the token" value="export AGNES_TOKEN=<your-token>" />
        <CopyValue label="Verify the connection" value="agnes auth whoami" />
      </Stack>
    ),
  }
}

function manualInstallSection(setup: SetupInstall): DetailSection {
  return {
    id: 'manual-install',
    title: 'Manual install',
    meta: 'For restricted environments, offline machines, or Windows — download the wheel yourself.',
    collapsible: 'closed',
    body: (
      <ol className={`${STACK} tw:list-decimal tw:pl-5`}>
        <li>
          Download the wheel from{' '}
          <AppLink href="/cli/download">{setup.server_url}/cli/download</AppLink>.
        </li>
        <li>
          <Stack>
            <p>
              Install it — from the directory the wheel downloaded into (the glob below matches
              whatever filename your browser saved, no need to type it out):
            </p>
            <CopyValue
              label="Install with uv"
              value="uv tool install ./agnes_the_ai_analyst-*.whl"
            />
            <CopyValue
              label="Or install with pip"
              value="python3 -m pip install --user ./agnes_the_ai_analyst-*.whl"
            />
            <p>
              On macOS (Homebrew) or recent Debian/Ubuntu, <code>pip install --user</code> is
              blocked by{' '}
              <AppLink
                href="https://peps.python.org/pep-0668/"
                target="_blank"
                rel="noopener noreferrer"
              >
                PEP 668
              </AppLink>{' '}
              — prefer <code>uv tool install</code> above. The <code>pip</code> command is for users
              with an activated virtualenv.
            </p>
            <p>
              If <code>agnes</code> is not found after install, ensure <code>~/.local/bin</code> is
              on your <code>PATH</code>:
            </p>
            <CopyValue label="Add ~/.local/bin to PATH" value={PATH_EXPORT} />
            <p>
              Add that line to your <code>~/.bashrc</code> or <code>~/.zshrc</code> to make it
              persistent.
            </p>
          </Stack>
        </li>
        <li>
          <Stack>
            <p>Seed the server URL:</p>
            <CopyValue
              label="Seed the server URL"
              value={`agnes config set-server "${setup.server_url}"`}
            />
          </Stack>
        </li>
        <li>
          Continue with <strong>Step 2 — Create a personal access token</strong> above.
        </li>
      </ol>
    ),
  }
}

function headlessSection(setup: SetupInstall): DetailSection {
  return {
    id: 'headless',
    title: 'CI and headless environments',
    body: (
      <p>
        Running in CI or a headless environment? Skip the browser sign-in: create a personal access
        token in <AppLink href="/settings/api">Settings › API &amp; CLI</AppLink>, then set{' '}
        <code>AGNES_SERVER={setup.server_url}</code> and <code>AGNES_TOKEN</code> in the job's
        environment. On a fresh runner also set <code>AGNES_LOCAL_DIR</code> so{' '}
        <code>agnes pull</code> has a workspace to download into.
      </p>
    ),
  }
}

export function setupScript(setup: SetupInstall): string | null | undefined {
  return setup.script?.replaceAll('{server_url}', setup.server_url)
}

export function setupSections(setup: SetupInstall, brand: string): DetailSection[] {
  const script = setupScript(setup)
  const quickInstall = script
    ? signedInQuickInstall(setup, brand, script)
    : signedOutQuickInstall(setup, brand)
  return [...quickInstall, tokenSection(), manualInstallSection(setup), headlessSection(setup)]
}
