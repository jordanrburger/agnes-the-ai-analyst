import { toast } from '../../patterns/toast'
import { agentMessageBody } from './agentExchange'
import { copyObtained } from '../../patterns/useCopy'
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
  const fromAgent = m.role === 'user' ? m.sender_agent : null
  const who = fromAgent
    ? `${fromAgent.name} (agent)`
    : m.role === 'user'
      ? 'You'
      : m.role === 'assistant'
        ? speaker
        : m.role
  const said = (text: string) =>
    stripTrailerFences(fromAgent ? agentMessageBody(text) : text).trim()
  const head = [`## ${who} · ${m.created_at ?? ''}`, '']
  const parts = m.parts ?? []
  if (parts.length === 0) return [...head, said(m.content ?? ''), '']
  return [
    ...head,
    ...parts.flatMap((part) =>
      part.type === 'text'
        ? [said(part.text), '']
        : part.type === 'context_cleared'
          ? ['Context cleared', '']
          : part.type === 'continued_from'
            ? [`Continued from ${part.source_title}`, '']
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

export const copyTranscript = async (...args: Parameters<typeof transcriptMarkdown>) => {
  const markdown = transcriptMarkdown(...args)
  markdown.catch(() => undefined)
  const copied = await copyObtained(markdown, { copied: 'Transcript copied', failed: null })
  if (copied) return
  try {
    await markdown
  } catch {
    toast.warning("Couldn't read this conversation")
    return
  }
  toast.warning("Couldn't copy to clipboard. Download the transcript instead.")
}
