import { Button } from '@keboola/design'
import type { ReactNode } from 'react'
import { CopyValue, SetupCopyChip } from '../../patterns'
import { AppLink } from '../../patterns/AppLink'
import { VerifySkillUse } from '../connect/VerifySkillUse'
import { Callout, Code } from './parts'
import { CODEX_SERVER_KEY, serverKey, verifyQuestion } from './serverKey'

export interface GuideStep {
  title: string
  body: ReactNode
  actions?: ReactNode
  extra?: ReactNode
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

function ExternalButton({
  href,
  variant,
  small = false,
  children,
}: {
  href: string
  variant: 'primary' | 'secondary'
  small?: boolean
  children: ReactNode
}) {
  return (
    <Button asChild variant={variant} size={small ? 'small' : undefined}>
      <AppLink href={href} external>
        {children}
      </AppLink>
    </Button>
  )
}

const VERIFY_SUCCESS =
  'Check the client’s activity for a call to this connector. If that call returned data, the connection is working.'

function Verify({ brand, where }: { brand: string; where: string }) {
  return (
    <>
      <p className="tw:m-0">{where}</p>
      <SetupCopyChip label="the question" value={verifyQuestion(brand)} />
      <p className="tw:m-0 tw:text-sm">{VERIFY_SUCCESS}</p>
    </>
  )
}

function connectionSteps(
  id: string,
  brand: string,
  url: string,
  brandShort?: string,
  claudeConnector = true,
): GuideStep[] {
  const verifyTitle = 'Check your connection'
  const key = serverKey(brandShort || brand)
  const codexKey = CODEX_SERVER_KEY
  switch (id) {
    case 'claude':
      return [
        {
          title: 'Open Connectors in Claude',
          body: (
            <p>
              Find <strong>{brand}</strong> in the list and click <strong>Connect</strong>.
            </p>
          ),
          actions: (
            <ExternalButton href={CLAUDE_CONNECTORS_URL} variant="primary">
              Open Claude connectors
            </ExternalButton>
          ),
          extra: (
            <>
              <p>
                Not in the list? Click <strong>Add custom connector</strong>, name it {brand} and
                paste this URL.
              </p>
              <SetupCopyChip label="connector URL" mono value={url} />
            </>
          ),
        },
        {
          title: 'Sign in and allow',
          body: (
            <p>
              Claude opens the {brand} sign-in. Use your work account, then click{' '}
              <strong>Allow</strong>.
            </p>
          ),
        },
        {
          title: 'Check your connection',
          body: (
            <>
              <p>In a new Claude chat, ask:</p>
              <SetupCopyChip label="the question" value={verifyQuestion(brand)} />
            </>
          ),
          extra: (
            <p>
              {VERIFY_SUCCESS} When Claude asks to use a {brand} tool that only reads, you can pick{' '}
              <strong>Always allow</strong>.
            </p>
          ),
        },
      ]
    case 'claude-code':
      return [
        {
          title: 'Add the server',
          body: <p>Run this once in a terminal.</p>,
          actions: (
            <SetupCopyChip
              label="the command"
              mono
              value={`claude mcp add --scope user --transport http ${key} ${url}`}
            />
          ),
          extra: claudeConnector ? (
            <p>
              Already connected {brand} in Claude on the web with the same account? Skip this, it's
              already in Claude Code.
            </p>
          ) : null,
        },
        {
          title: 'Sign in',
          body: (
            <p>
              Start a new Claude Code session, run <Code>/mcp</Code>, choose <strong>{key}</strong>{' '}
              and pick <strong>Authenticate</strong>.
            </p>
          ),
        },
        {
          title: 'Check your connection',
          body: <Verify brand={brand} where="In that session, ask:" />,
        },
      ]
    case 'codex':
      return [
        {
          title: 'Add the server',
          body: <p>Run this once in a terminal. Codex opens your browser to sign in to {brand}.</p>,
          actions: (
            <SetupCopyChip
              label="the command"
              mono
              value={`codex mcp add ${codexKey} --url ${url}`}
            />
          ),
          extra: (
            <p>
              Needs the Codex CLI (<Code>npm i -g @openai/codex</Code>). One setup covers the CLI,
              the app and the IDE extension.
            </p>
          ),
        },
        {
          title: 'Sign in',
          body: <p>Start a new Codex session. If the browser didn't open, run:</p>,
          actions: <SetupCopyChip label="the command" mono value={`codex mcp login ${codexKey}`} />,
        },
        {
          title: verifyTitle,
          body: <Verify brand={brand} where="Ask Codex:" />,
          extra: (
            <p>
              For data on your laptop and your skills, see{' '}
              <AppLink href="/documentation/using-agnes-from-codex">
                Using {brand} from Codex
              </AppLink>
              .
            </p>
          ),
        },
      ]
    case 'cursor': {
      const json = JSON.stringify({ mcpServers: { [key]: { url } } }, null, 2)
      return [
        {
          title: 'Add the server',
          body: (
            <p>
              Add this to <Code>~/.cursor/mcp.json</Code>, or to <Code>.cursor/mcp.json</Code> for
              one project.
            </p>
          ),
          actions: <SetupCopyChip label="the config" mono value={json} />,
        },
        {
          title: 'Sign in',
          body: (
            <p>
              Open <strong>Settings › MCP</strong>, click sign in next to <strong>{key}</strong> and
              approve access in the browser.
            </p>
          ),
        },
        {
          title: verifyTitle,
          body: <Verify brand={brand} where="In Agent mode, ask:" />,
        },
      ]
    }
    case 'vscode-copilot': {
      const json = JSON.stringify({ servers: { [key]: { type: 'http', url } } }, null, 2)
      return [
        {
          title: 'Add the server',
          body: (
            <p>
              Add this to <Code>.vscode/mcp.json</Code>. Needs VS Code 1.101+ with Copilot Chat.
            </p>
          ),
          actions: <SetupCopyChip label="the config" mono value={json} />,
        },
        {
          title: 'Sign in',
          body: (
            <p>
              Sign in to {brand} in the browser and click <strong>Allow</strong>. Then in Copilot
              Chat switch to <strong>Agent</strong> and turn on <strong>{key}</strong> under tools.
            </p>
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
            <p>
              In ChatGPT's connector settings, add a <strong>custom connector</strong> with this
              URL. Your plan needs to support custom connectors.
            </p>
          ),
          actions: <SetupCopyChip label="connector URL" mono value={url} />,
        },
        {
          title: 'Sign in',
          body: <p>ChatGPT opens the {brand} sign-in. Approve access to finish.</p>,
        },
        {
          title: verifyTitle,
          body: <Verify brand={brand} where="In a new chat, ask:" />,
        },
      ]
    default:
      return []
  }
}

export function guideSteps(
  id: string,
  brand: string,
  url: string,
  brandShort?: string,
  claudeConnector = true,
): GuideStep[] {
  const steps = connectionSteps(id, brand, url, brandShort, claudeConnector)
  if (steps.length === 0) return steps
  const choice =
    id === 'claude-code'
      ? 'claude-code'
      : id === 'claude' || id === 'claude-desktop' || id === 'claude-ai'
        ? 'claude'
        : 'other'
  return [
    ...steps,
    {
      title: 'Verify the source of an answer',
      body: <VerifySkillUse key={id} choice={choice} brand={brand} />,
    },
  ]
}

export function ConnectGuide({
  agentId,
  brand,
  url,
  brandShort,
  claudeConnector,
}: {
  agentId: string
  brand: string
  url: string
  brandShort?: string
  claudeConnector: boolean
}) {
  const steps = guideSteps(agentId, brand, url, brandShort, claudeConnector)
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
            {step.actions ? (
              <div className="tw:flex tw:flex-wrap tw:gap-2">{step.actions}</div>
            ) : null}
            {step.extra}
          </div>
        </li>
      ))}
    </ol>
  )
}
