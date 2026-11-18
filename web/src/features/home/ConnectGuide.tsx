import { Button, ButtonInline, Collapsible } from '@keboola/design'
import type { ReactNode } from 'react'
import { CopyValue } from '../../patterns'
import { AppLink } from '../../patterns/AppLink'
import { Callout, Code } from './parts'
import { CODEX_SERVER_KEY, serverKey, verifyQuestion } from './serverKey'

interface GuideStep {
  title: string
  body: ReactNode
}

export function adminRequest(brand: string, url: string) {
  return `Hi — could you add our internal data tool ${brand} as a custom connector in our Claude workspace? On Team/Enterprise plans only an admin can do this.

Steps (admin console → Connectors → Add custom connector):
  Name: ${brand}
  URL:  ${url}

It's per-user authenticated — each person signs in with their own account, and ${brand}'s permissions limit them to only the data they're already allowed to see. It's a network connection to our ${brand} server only; it gives Claude no access to anyone's files or computer.

Thanks!`
}

function TeamPlanNote({ brand, url }: { brand: string; url: string }) {
  return (
    <Callout title="On a Team or Enterprise plan?">
      Only a workspace admin can add a custom connector, so <strong>Add custom connector</strong> is
      greyed out for everyone else. That's expected: check the Connectors list first, since one
      admin adding it once covers the whole workspace. Still not there? Send your admin this
      request.
      <div className="tw:mt-2">
        <CopyValue label="Copy request for your admin" value={adminRequest(brand, url)} />
      </div>
    </Callout>
  )
}

const CLAUDE_CONNECTORS_URL = 'https://claude.ai/customize/connectors'

export function claudeAddUrl(brand: string, url: string) {
  return `${CLAUDE_CONNECTORS_URL}?modal=add-custom-connector&connectorName=${encodeURIComponent(brand)}&connectorUrl=${encodeURIComponent(url)}`
}

function ExternalButton({
  href,
  variant,
  children,
}: {
  href: string
  variant: 'primary' | 'secondary'
  children: ReactNode
}) {
  return (
    <Button asChild variant={variant}>
      <AppLink href={href} external>
        {children}
      </AppLink>
    </Button>
  )
}

export function AdminRequestFold({ brand, url }: { brand: string; url: string }) {
  return (
    <Collapsible>
      <Collapsible.Trigger asChild>
        <ButtonInline>On a Team or Enterprise plan?</ButtonInline>
      </Collapsible.Trigger>
      <Collapsible.Content>
        <div className="tw:mt-2 tw:flex tw:flex-col tw:gap-2">
          <p className="tw:m-0">
            Only a workspace owner can add a custom connector, so <strong>Add to Claude</strong> may
            be greyed out for you. Check the Connectors list first, since one owner adding it once
            covers the whole workspace. Still not there? Send your Claude admin this request.
          </p>
          <CopyValue label="Copy request for your admin" value={adminRequest(brand, url)} />
        </div>
      </Collapsible.Content>
    </Collapsible>
  )
}

function Verify({ brand, where }: { brand: string; where: string }) {
  return (
    <>
      <p className="tw:m-0">{where}</p>
      <CopyValue label="Ask this" value={verifyQuestion(brand)} />
      <p className="tw:m-0 tw:text-muted-foreground">
        If {brand} answers with the data and documents you can reach, you're set.
      </p>
    </>
  )
}

function guideSteps(id: string, brand: string, url: string, brandShort?: string): GuideStep[] {
  const verifyTitle = 'Check it works'
  const key = serverKey(brandShort || brand)
  const codexKey = CODEX_SERVER_KEY
  switch (id) {
    case 'claude':
      return [
        {
          title: `Connect ${brand} in Claude`,
          body: (
            <>
              <p className="tw:m-0">
                If your Claude admin already added {brand} for everyone, open{' '}
                <strong>Claude › Customize › Connectors</strong> and click <strong>Connect</strong>{' '}
                next to it.
              </p>
              <div>
                <ExternalButton href={CLAUDE_CONNECTORS_URL} variant="primary">
                  Open Claude connectors
                </ExternalButton>
              </div>
              <div className="tw:flex tw:flex-col tw:gap-3 tw:rounded-lg tw:bg-muted tw:p-4">
                <p className="tw:m-0">
                  <strong>Don't see {brand} there?</strong> Add it yourself. Claude opens with{' '}
                  {brand} already filled in, so you only click <strong>Add</strong> and then{' '}
                  <strong>Connect</strong>.
                </p>
                <div>
                  <ExternalButton href={claudeAddUrl(brand, url)} variant="secondary">
                    Add to Claude
                  </ExternalButton>
                </div>
                <CopyValue label="Or paste this connector URL" value={url} />
                <AdminRequestFold brand={brand} url={url} />
              </div>
            </>
          ),
        },
        {
          title: 'Sign in, then choose Always allow',
          body: (
            <>
              <p className="tw:m-0">
                Claude opens the {brand} sign-in. Use your usual account and click{' '}
                <strong>Allow</strong>.
              </p>
              <p className="tw:m-0">
                The first time Claude uses {brand} in a chat, choose <strong>Always allow</strong>{' '}
                so it stops asking.
              </p>
            </>
          ),
        },
        {
          title: 'Check it works',
          body: (
            <>
              <p className="tw:m-0">In a new chat with {brand} turned on, ask:</p>
              <CopyValue label="Ask this" value={verifyQuestion(brand)} />
              <p className="tw:m-0 tw:text-muted-foreground">
                If {brand} answers with the data and documents you can reach, you're set.
              </p>
            </>
          ),
        },
      ]
    case 'claude-code':
      return [
        {
          title: 'Add the server',
          body: (
            <>
              <p className="tw:m-0">Needs Claude Code installed. Run this once in a terminal:</p>
              <CopyValue
                label="Command"
                value={`claude mcp add --scope user --transport http ${key} ${url}`}
              />
              <p className="tw:m-0 tw:text-muted-foreground">
                The server appears in a new Claude Code session, not in the one you run the command
                in. Already connected Claude on the web with the same account? Then {brand} is
                already available in Claude Code — no need to run the command.
              </p>
            </>
          ),
        },
        {
          title: 'Sign in',
          body: (
            <ol className="tw:m-0 tw:pl-5">
              <li>Start a new Claude Code session.</li>
              <li>
                Run <Code>/mcp</Code> in Claude Code.
              </li>
              <li>
                Choose <strong>{key}</strong> and select <strong>Authenticate</strong>.
              </li>
              <li>Approve access in your browser after signing in to {brand}.</li>
            </ol>
          ),
        },
        {
          title: verifyTitle,
          body: <Verify brand={brand} where="Once you've authenticated, ask your assistant:" />,
        },
      ]
    case 'codex':
      return [
        {
          title: 'Add the server',
          body: (
            <>
              <p className="tw:m-0">
                Requires the Codex CLI (<Code>npm i -g @openai/codex</Code>). Run this once in a
                terminal; Codex opens your browser to sign in to {brand}. One setup covers the Codex
                CLI, the Codex app and the IDE extension.
              </p>
              <CopyValue label="Command" value={`codex mcp add ${codexKey} --url ${url}`} />
            </>
          ),
        },
        {
          title: 'Sign in',
          body: (
            <>
              <p className="tw:m-0">
                If the browser did not open, or you need to sign in again later, run:
              </p>
              <CopyValue label="Command" value={`codex mcp login ${codexKey}`} />
              <p className="tw:m-0">
                Start a new Codex session to pick the server up. <Code>codex mcp list</Code> shows
                that <strong>{codexKey}</strong> is configured.
              </p>
            </>
          ),
        },
        {
          title: verifyTitle,
          body: (
            <>
              <Verify brand={brand} where="Once you've authenticated, ask Codex:" />
              <p className="tw:m-0">
                This connects the server tools only. For data on your laptop, your skills and
                session sync, follow{' '}
                <AppLink href="/documentation/using-agnes-from-codex">
                  Using {brand} from Codex
                </AppLink>
                ; that setup takes this server over.
              </p>
            </>
          ),
        },
      ]
    case 'cursor': {
      const json = JSON.stringify({ mcpServers: { [key]: { url } } }, null, 2)
      return [
        {
          title: 'Add the server',
          body: (
            <>
              <p className="tw:m-0">
                Requires a recent Cursor build with MCP support. Create or edit{' '}
                <Code>.cursor/mcp.json</Code> (per project) or <Code>~/.cursor/mcp.json</Code>{' '}
                (global):
              </p>
              <CopyValue label=".cursor/mcp.json" value={json} />
            </>
          ),
        },
        {
          title: 'Sign in',
          body: (
            <ol className="tw:m-0 tw:pl-5">
              <li>
                Open <strong>Settings → MCP</strong>; the <strong>{key}</strong> server appears in
                the list.
              </li>
              <li>Click the sign-in action next to it — a browser opens for the {brand} login.</li>
              <li>Approve access; the tools become available in Agent and Composer.</li>
            </ol>
          ),
        },
        {
          title: verifyTitle,
          body: <Verify brand={brand} where="In Agent or Composer, ask:" />,
        },
      ]
    }
    case 'vscode-copilot': {
      const json = JSON.stringify({ servers: { [key]: { type: 'http', url } } }, null, 2)
      return [
        {
          title: 'Add the server',
          body: (
            <>
              <p className="tw:m-0">
                Requires VS Code 1.101+ with the GitHub Copilot Chat extension. Either run{' '}
                <strong>MCP: Add Server</strong> from the Command Palette, choose{' '}
                <strong>HTTP</strong>, paste the connector URL and name it <strong>{key}</strong>;
                or commit this to the workspace:
              </p>
              <CopyValue label=".vscode/mcp.json" value={json} />
            </>
          ),
        },
        {
          title: 'Sign in',
          body: (
            <ol className="tw:m-0 tw:pl-5">
              <li>
                Sign in to {brand} in the browser and click <strong>Allow</strong>.
              </li>
              <li>
                Open <strong>Copilot Chat</strong> and switch the mode selector to{' '}
                <strong>Agent</strong>.
              </li>
              <li>
                Click the tools icon and enable <strong>{key}</strong>.
              </li>
            </ol>
          ),
        },
        {
          title: verifyTitle,
          body: <Verify brand={brand} where="In Agent mode, ask:" />,
        },
      ]
    }
    case 'claude-desktop':
      return [
        {
          title: 'Add the connector',
          body: (
            <>
              <ol className="tw:m-0 tw:pl-5">
                <li>
                  Open <strong>Settings → Connectors</strong>. Already there? Click {brand} and skip
                  to Sign in.
                </li>
                <li>
                  Not listed? Click <strong>Add custom connector</strong>, name it{' '}
                  <strong>{brand}</strong>, paste the connector URL and click <strong>Add</strong>.{' '}
                  {brand} isn't in the directory, so don't search for it there.
                </li>
              </ol>
              <TeamPlanNote brand={brand} url={url} />
            </>
          ),
        },
        {
          title: 'Sign in',
          body: (
            <ol className="tw:m-0 tw:pl-5">
              <li>Claude opens a browser window.</li>
              <li>Sign in to {brand} with your usual identity provider.</li>
              <li>
                Click <strong>Allow</strong> on the consent screen.
              </li>
            </ol>
          ),
        },
        {
          title: verifyTitle,
          body: <Verify brand={brand} where="In a new conversation, ask:" />,
        },
      ]
    case 'claude-ai':
      return [
        {
          title: 'Add the connector',
          body: (
            <>
              <ol className="tw:m-0 tw:pl-5">
                <li>
                  Go to <strong>Settings → Connectors</strong>. Already there? Click {brand} and
                  skip to Sign in.
                </li>
                <li>
                  Not listed? Choose <strong>Add custom connector</strong>, name it{' '}
                  <strong>{brand}</strong>, paste the connector URL and confirm.
                </li>
              </ol>
              <TeamPlanNote brand={brand} url={url} />
            </>
          ),
        },
        {
          title: 'Sign in',
          body: (
            <ol className="tw:m-0 tw:pl-5">
              <li>Complete the browser sign-in and approve the consent screen.</li>
              <li>Enable the connector in a chat to give Claude its tools.</li>
            </ol>
          ),
        },
        {
          title: verifyTitle,
          body: <Verify brand={brand} where="In a chat with the connector enabled, ask:" />,
        },
      ]
    case 'chatgpt':
      return [
        {
          title: 'Add the connector',
          body: (
            <>
              <ol className="tw:m-0 tw:pl-5">
                <li>
                  Open the connector settings and add a <strong>custom connector</strong> (needs a
                  plan that supports custom connectors).
                </li>
                <li>Paste the connector URL.</li>
              </ol>
              <CopyValue label="Connector URL" value={url} />
            </>
          ),
        },
        {
          title: 'Sign in',
          body: (
            <ol className="tw:m-0 tw:pl-5">
              <li>ChatGPT opens the browser for sign-in.</li>
              <li>Approve the consent screen to finish.</li>
            </ol>
          ),
        },
        {
          title: verifyTitle,
          body: <Verify brand={brand} where="Ask the assistant:" />,
        },
      ]
    default:
      return []
  }
}

export function ConnectGuide({
  agentId,
  brand,
  url,
  brandShort,
}: {
  agentId: string
  brand: string
  url: string
  brandShort?: string
}) {
  const steps = guideSteps(agentId, brand, url, brandShort)
  return (
    <ol className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:p-0">
      {steps.map((step, index) => (
        <li
          key={step.title}
          className={`tw:flex tw:gap-4 tw:py-5 tw:text-sm${index > 0 ? ' tw:border-t tw:border-border' : ''}`}
        >
          <span
            aria-hidden
            className="tw:flex tw:size-6 tw:shrink-0 tw:items-center tw:justify-center tw:rounded-full tw:bg-muted tw:text-sm tw:font-semibold tw:text-muted-foreground"
          >
            {index + 1}
          </span>
          <div className="tw:flex tw:min-w-0 tw:flex-1 tw:flex-col tw:gap-3">
            <h3 className="tw:m-0 tw:text-base tw:font-semibold tw:text-foreground">
              <span className="tw:sr-only">Step {index + 1}: </span>
              {step.title}
            </h3>
            {step.body}
          </div>
        </li>
      ))}
    </ol>
  )
}
