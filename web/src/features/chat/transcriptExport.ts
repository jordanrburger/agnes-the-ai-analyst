import { copyToClipboard } from '@keboola/design'
import { toast } from '../../patterns/toast'
import type { ChatApi } from './api'
import type { HistoryMessage } from './model'
import { maskSecrets } from './secretMask'
import { stepLabels } from './stepLabels'
import { stripTrailerFences } from './trailerFences'

const newestFirstMessages = async (client: ChatApi, chatId: string) => {
  const first = await client.messages(chatId, true)
  let messages = first.messages
  let cursor = first.nextCursor
  while (cursor) {
    const page = await client.older(chatId, cursor)
    messages = [...page.messages, ...messages]
    cursor = page.nextCursor
  }
  return messages
}

const forwardMessages = async (client: ChatApi, chatId: string) => {
  let page = await client.forward(chatId, null)
  let messages = page.messages
  while (page.nextCursor) {
    page = await client.forward(chatId, page.nextCursor)
    messages = [...messages, ...page.messages]
  }
  return messages
}

const allMessages = (client: ChatApi, chatId: string, newestFirst: boolean) =>
  newestFirst ? newestFirstMessages(client, chatId) : forwardMessages(client, chatId)

const messageLines = (m: HistoryMessage, speaker: string): string[] => {
  const who = m.role === 'user' ? 'You' : m.role === 'assistant' ? speaker : m.role
  const head = [`## ${who} · ${m.created_at ?? ''}`, '']
  const parts = m.parts ?? []
  if (parts.length === 0) return [...head, stripTrailerFences(m.content ?? '').trim(), '']
  return [
    ...head,
    ...parts.flatMap((part) =>
      part.type === 'text'
        ? [stripTrailerFences(part.text).trim(), '']
        : part.type === 'context_cleared'
          ? ['Context cleared', '']
          : [
              `<details><summary>tool: ${stepLabels(part.tool, part.args ?? {}).past} (${part.tool})</summary>`,
              '',
              '```json',
              JSON.stringify(maskSecrets(part.args ?? {}), null, 2),
              '```',
              '',
              '</details>',
              '',
            ],
    ),
  ]
}

export const transcriptMarkdown = async (
  client: ChatApi,
  chatId: string,
  title: string,
  speaker: string,
  newestFirst: boolean,
) => {
  const messages = await allMessages(client, chatId, newestFirst)
  return [
    `# ${title}`,
    '',
    `Session: \`${chatId}\``,
    `Exported: ${new Date().toISOString()}`,
    '',
    ...messages.flatMap((m) => messageLines(m, speaker)),
  ].join('\n')
}

const canWriteLazily = () =>
  typeof ClipboardItem !== 'undefined' &&
  typeof navigator.clipboard?.write === 'function' &&
  window.isSecureContext

const copyText = async (markdown: string) => {
  try {
    await copyToClipboard(markdown)
    toast.success('Transcript copied')
  } catch {
    toast.warning("Couldn't copy to clipboard")
  }
}

export const copyTranscript = async (...args: Parameters<typeof transcriptMarkdown>) => {
  const markdown = transcriptMarkdown(...args)
  markdown.catch(() => undefined)
  if (canWriteLazily()) {
    const blob = markdown.then((text) => new Blob([text], { type: 'text/plain' }))
    blob.catch(() => undefined)
    const written = await navigator.clipboard
      .write([new ClipboardItem({ 'text/plain': blob })])
      .then(
        () => true,
        () => false,
      )
    if (written) {
      toast.success('Transcript copied')
      return
    }
  }
  let text: string
  try {
    text = await markdown
  } catch {
    toast.warning("Couldn't read this conversation")
    return
  }
  await copyText(text)
}
