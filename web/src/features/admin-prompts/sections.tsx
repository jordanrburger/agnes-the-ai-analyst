import { Alert, Badge } from '@keboola/design'
import { CodeBlock, Note, StatusMark, Timestamp } from '../../patterns'
import { copyText } from '../../patterns/useCopy'
import { currentBrand } from '../../brand'
import type {
  DangerAction,
  FormField,
  FormSection,
  FormValues,
  SelectOption,
  SubmitConfirm,
} from '../../patterns/FormPage'
import {
  failureMessage,
  presentPrompts,
  type Prompt,
  type PromptKind,
  type PromptsApi,
  type PromptsData,
  type SourceMode,
} from './api'

export interface SectionDeps {
  client: PromptsApi
  saved: (message: string) => Promise<void>
  failed: (message: string) => void
  showPreview: (title: string, content: string) => void
}

interface KindCopy {
  title: string
  description: string
  bindable: boolean
}

const KINDS: Record<PromptKind, KindCopy> = {
  install: {
    title: 'Install prompt',
    description:
      "The setup guide an analyst's agent follows. One text, served twice: /setup (signed in, with the person's login) and /llms.txt (public, no secrets — what an agent fetches from the two-line prompt on /home).",
    bindable: true,
  },
  workspace: {
    title: 'Workspace prompt',
    description: 'The CLAUDE.md seeded into each analyst workspace.',
    bindable: true,
  },
  'facts-extraction': {
    title: 'Facts extraction prompt',
    description:
      "The system prompt the extraction pipeline's LLM facts stage sends per crawled document. Plain text (never Jinja-rendered) and not git-bindable — editor only. A change reaches new and changed documents; existing documents change only when an admin starts a re-read on the source.",
    bindable: false,
  },
}

const SAVE_CONFIRM: SubmitConfirm = {
  title: 'Save this override?',
  body: 'Replaces what every analyst gets from now on (the /setup page and the clipboard CTA both read this override).',
  label: 'Save',
}

const UNBIND_CONFIRM: SubmitConfirm = {
  title: 'Switch back to the editor?',
  body: 'Every analyst gets the editor override from now on, or the shipped default when there is none. Its text opens here for editing after the switch.',
  label: 'Switch',
}

function bindConfirm(path: string): SubmitConfirm {
  return {
    title: 'Bind to this repo file?',
    body: `Every analyst gets the rendered content of "${path}" from now on, replacing whatever this prompt currently serves.`,
    label: 'Bind',
  }
}

function modeOf(values: FormValues): SourceMode {
  return values.source_mode === 'git' ? 'git' : 'editor'
}

function chosenPath(values: FormValues): string {
  const manual = String(values.git_path_manual ?? '').trim()
  return manual || String(values.git_path ?? '')
}

function initialPath(kind: PromptKind, prompt: Prompt, data: PromptsData): string {
  if (prompt.git_path) return prompt.git_path
  const suggested = data.files.suggested[kind]
  return suggested && data.files.files.includes(suggested) ? suggested : ''
}

function fileOptions(prompt: Prompt, data: PromptsData): SelectOption[] {
  const files = [...data.files.files]
  if (prompt.git_path && !files.includes(prompt.git_path)) files.unshift(prompt.git_path)
  return files.map((file) => ({ value: file, label: file }))
}

function Provenance({ prompt }: { prompt: Prompt }) {
  if (prompt.source_mode === 'git') {
    return (
      <Badge variant="pill" color="blue-inverse">
        Git · bound to {prompt.git_path || '(default)'}
      </Badge>
    )
  }
  return prompt.content !== null && prompt.content !== undefined ? (
    <Badge variant="pill" color="green-inverse">
      Editor override (active)
    </Badge>
  ) : (
    <Badge variant="pill" color="gray-inverse">
      Editor · using shipped default
    </Badge>
  )
}

function Divergence({ prompt }: { prompt: Prompt }) {
  if (prompt.source_mode !== 'git' || !prompt.git_path) return null
  if (prompt.diverged) {
    return (
      <span title="Repo file changed since bind — click Bind to re-stamp, or Sync now then reload.">
        <StatusMark tone="needs-you" label="Diverged from repo" />
      </span>
    )
  }
  return (
    <StatusMark tone="ready" label={`In sync @ ${(prompt.current_blob_sha ?? '').slice(0, 7)}`} />
  )
}

function Updated({ copy, prompt }: { copy: KindCopy; prompt: Prompt }) {
  return (
    <>
      {copy.description}
      {prompt.updated_at && (
        <>
          {' '}
          Updated <Timestamp value={prompt.updated_at} />
          {prompt.updated_by ? ` by ${prompt.updated_by}` : ''}.
        </>
      )}
    </>
  )
}

function InstallGuidance() {
  return (
    <Alert mode="collapsible" variant="info" title="Writing the install prompt" defaultOpen={false}>
      <ul>
        <li>
          Write it as documentation, not orders to a model. Text that addresses the model about the
          person reads as an injection attempt.
        </li>
        <li>
          On <code>/llms.txt</code> your text replaces the whole middle of the document; the
          preamble and the &quot;When it is done&quot; section are fixed. Use{' '}
          <em>Preview as /llms.txt</em> to see exactly what an agent fetches.
        </li>
        <li>
          Variables: <code>{'{{ server.url }}'}</code>, <code>{'{{ server.hostname }}'}</code>,{' '}
          <code>{'{{ instance.name }}'}</code>, <code>{'{{ today }}'}</code>.{' '}
          <code>{'{{ user }}'}</code> is set on <code>/setup</code> and empty on{' '}
          <code>/llms.txt</code> — guard it with <code>{'{% if user %}'}</code>. Never write a token
          placeholder; the CLI exchanges the person&apos;s one-time setup code itself.
        </li>
      </ul>
    </Alert>
  )
}

function Intro({ kind, data }: { kind: PromptKind; data: PromptsData }) {
  const firstBindable = presentPrompts(data).find(([k]) => KINDS[k].bindable)?.[0]
  const needsRepo = kind === firstBindable && !data.files.iwt_configured
  if (kind !== 'install' && !needsRepo) return null
  return (
    <>
      {kind === 'install' && <InstallGuidance />}
      {needsRepo && (
        <Note
          tone="neutral"
          action={{ label: 'Template repository', href: '/admin/prompts?tab=repo' }}
        >
          Git mode needs an Initial Workspace Template repo. Register one on the Template repository
          tab first.
        </Note>
      )}
    </>
  )
}

function editorFields(kind: PromptKind, prompt: Prompt, deps: SectionDeps): FormField[] {
  const bound = prompt.source_mode === 'git'
  const inEditor = (values: FormValues) => modeOf(values) === 'editor'
  const preview = (surface: 'setup' | 'llms_txt', title: string) => async (content: string) => {
    try {
      deps.showPreview(title, await deps.client.preview(kind, content, surface))
    } catch (error) {
      deps.failed(failureMessage(error))
    }
  }
  const copyRendered = async (content: string) => {
    try {
      const rendered = await deps.client.preview(kind, content)
      if (await copyText(rendered, { copied: null, failed: null }))
        await deps.saved('Copied rendered prompt to clipboard')
      else deps.failed('Clipboard blocked — use Preview and copy manually')
    } catch (error) {
      deps.failed(failureMessage(error))
    }
  }
  return [
    {
      kind: 'readonly',
      name: 'unbind_note',
      label: 'Prompt',
      visibleWhen: (values) => bound && inEditor(values),
      value:
        'Save switches this prompt back to its editor override, kept from before it was bound. Edit it after the switch.',
    },
    {
      kind: 'code',
      name: 'content',
      label: 'Prompt',
      required: true,
      visibleWhen: (values) => !bound && inEditor(values),
      compareTo: prompt.default,
      compareLabel: 'Compare with default',
      tools: [
        { label: 'Preview', run: preview('setup', 'Preview') },
        { label: 'Copy rendered', run: copyRendered },
        ...(kind === 'install'
          ? [{ label: 'Preview as /llms.txt', run: preview('llms_txt', 'Preview as /llms.txt') }]
          : []),
      ],
    },
  ]
}

function gitFields(prompt: Prompt, data: PromptsData): FormField[] {
  const inGit = (values: FormValues) => modeOf(values) === 'git'
  const options = fileOptions(prompt, data)
  return [
    {
      kind: 'select',
      name: 'git_path',
      label: 'Repo file',
      visibleWhen: inGit,
      options:
        options.length > 0 ? options : [{ value: '', label: '(no files — Sync the IWT repo)' }],
      help: "Bound content is read-only here — edit it in the repo + click “Sync now” on the Template repository tab. If the badge shows diverged, re-click Bind to accept the repo's current version as the new baseline.",
    },
    {
      kind: 'text',
      name: 'git_path_manual',
      label: 'Or type a path manually',
      visibleWhen: inGit,
      placeholder:
        'repo-relative path (e.g. workspace/CLAUDE.md or install-prompt/template.md.tmpl)',
    },
    {
      kind: 'readonly',
      name: 'bound_content',
      label: 'Bound content',
      visibleWhen: (values) => inGit(values) && prompt.source_mode === 'git',
      value: <CodeBlock code={prompt.content ?? ''} label="Bound content" />,
    },
  ]
}

export function promptSection(
  kind: PromptKind,
  prompt: Prompt,
  data: PromptsData,
  deps: SectionDeps,
): FormSection {
  const copy = KINDS[kind]
  const modeField: FormField[] = copy.bindable
    ? [
        {
          kind: 'select',
          name: 'source_mode',
          label: 'Source',
          options: [
            { value: 'editor', label: 'Editor override' },
            ...(data.files.iwt_configured || prompt.source_mode === 'git'
              ? [{ value: 'git', label: 'Git (from IWT repo)' }]
              : []),
          ],
        },
      ]
    : []
  return {
    id: kind,
    title: copy.title,
    description: <Updated copy={copy} prompt={prompt} />,
    badges: (
      <>
        <Provenance prompt={prompt} />
        <Divergence prompt={prompt} />
      </>
    ),
    intro: <Intro kind={kind} data={data} />,
    fields: [
      ...modeField,
      ...editorFields(kind, prompt, deps),
      ...(copy.bindable ? gitFields(prompt, data) : []),
    ],
    values: {
      source_mode: prompt.source_mode === 'git' ? 'git' : 'editor',
      content: prompt.source_mode === 'git' ? prompt.default : (prompt.content ?? prompt.default),
      git_path: initialPath(kind, prompt, data),
      git_path_manual: '',
    },
    revision: prompt.source_mode === 'git' ? 'git' : 'editor',
    submitConfirm: (values) => {
      if (modeOf(values) === 'git') return bindConfirm(chosenPath(values))
      return prompt.source_mode === 'git' ? UNBIND_CONFIRM : SAVE_CONFIRM
    },
    onSubmit: async (values) => {
      const mode = modeOf(values)
      let rereadNotice: string | undefined
      try {
        if (mode === 'git') {
          const path = chosenPath(values)
          if (!path) throw new Error('Pick a file from the IWT repo or type its path.')
          await deps.client.bindGit(kind, path)
        } else if (prompt.source_mode === 'git') {
          await deps.client.setSource(kind, 'editor')
        } else {
          const result = await deps.client.save(kind, String(values.content ?? ''))
          rereadNotice = result.reread_notice?.message as string | undefined
        }
      } catch (error) {
        throw new Error(failureMessage(error), { cause: error })
      }
      await deps.saved(
        mode === 'git'
          ? 'Bound'
          : prompt.source_mode === 'git'
            ? 'Switched to the editor'
            : rereadNotice
              ? `Prompt saved. ${rereadNotice}`
              : 'Prompt saved.',
      )
    },
  }
}

export function resetActions(data: PromptsData, deps: SectionDeps): DangerAction[] {
  return presentPrompts(data)
    .filter(
      ([, prompt]) =>
        prompt.source_mode !== 'git' && prompt.content !== null && prompt.content !== undefined,
    )
    .map(([kind]) => ({
      id: `reset-${kind}`,
      title: `Reset the ${KINDS[kind].title.toLowerCase()}`,
      description: `Go back to the prompt ${currentBrand().full} ships with.`,
      actionLabel: 'Reset to default',
      confirmTitle: 'Reset to the shipped default?',
      confirmBody:
        'The override in this editor is replaced by the built-in default and cannot be recovered. Copy it out first if you might want it back.',
      confirmLabel: 'Reset to default',
      resetSections: [kind],
      onConfirm: async () => {
        await deps.client.reset(kind)
        await deps.saved('Reset to default')
      },
    }))
}
