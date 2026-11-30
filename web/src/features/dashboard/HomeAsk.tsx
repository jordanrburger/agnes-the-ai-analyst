import { FileText, History, Paperclip, Puzzle, Table2 } from '@keboola/design/icons'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { AskBar } from '../../patterns/AskBar'
import { RAIL_SESSIONS_KEY } from '../../chrome/history/RailHistory'
import { askInChat, openChatTool, type ChatTool } from '../../patterns/askHandoff'
import { toast } from '../../patterns/toast'

export { askInChat }
import { type HomeSummary, type homeDashboardApi } from './api'
import { useLivePins } from './livePins'
import { agentResults, isResumableChat, type DaySignals } from './model'
import { usePreparedChat, type ChatPreparation } from '../chat/preparedChat'
import { pickStarters, PROMPTS_SHOWN } from './starters'

export { PROMPTS_SHOWN }

const MAX_FILES = 8

const MAX_FILE_BYTES = 20 * 1024 * 1024

const UPLOAD_ACCEPT =
  '.csv,.tsv,.json,.parquet,.xlsx,.xls,image/*,.pdf,.txt,.md,.doc,.docx,.ppt,.pptx'

interface Tool {
  id: ChatTool | 'upload'
  label: string
  icon: ReactNode
  startsGroup?: boolean
}

const TOOLS: Tool[] = [
  { id: 'upload', label: 'Upload files', icon: <Paperclip size={16} /> },
  { id: 'existing', label: 'From another chat', icon: <History size={16} /> },
  { id: 'artifact', label: 'Artifact', icon: <FileText size={16} /> },
  { id: 'data', label: 'Spreadsheet to query', icon: <Table2 size={16} />, startsGroup: true },
  { id: 'store', label: 'Skill, agent or plugin', icon: <Puzzle size={16} /> },
]

export function Composer({
  brand,
  client,
  summary,
  day,
  draft,
  preparation = null,
  column = false,
}: {
  brand: string
  client: ReturnType<typeof homeDashboardApi>
  summary: HomeSummary
  day?: DaySignals
  draft?: { text: string; caret: number; at: number } | null
  preparation?: ChatPreparation | null
  column?: boolean
}) {
  const [value, setValue] = useState('')
  const prepared = usePreparedChat(preparation)
  const box = useRef<HTMLDivElement | null>(null)
  useEffect(() => {
    if (!draft) return
    setValue(draft.text)
    const frame = requestAnimationFrame(() => {
      const field = box.current?.querySelector<HTMLTextAreaElement>('textarea')
      if (!field) return
      field.scrollIntoView({ block: 'center', behavior: 'smooth' })
      field.focus({ preventScroll: true })
      const at = draft.caret >= 0 ? draft.caret : draft.text.length
      field.setSelectionRange(at, at)
    })
    return () => cancelAnimationFrame(frame)
  }, [draft])
  const [asking, setAsking] = useState(false)
  const [files, setFiles] = useState<{ id: string; file: File; preview?: string }[]>([])
  const previews = useRef(new Set<string>())
  useEffect(() => {
    const urls = previews.current
    return () => {
      urls.forEach((url) => URL.revokeObjectURL(url))
      urls.clear()
    }
  }, [])
  const addFiles = (list: File[]) => {
    const oversize = list.filter((file) => file.size > MAX_FILE_BYTES)
    if (oversize.length > 0)
      toast.warning(
        oversize.length === 1
          ? `${oversize[0]?.name || 'That file'} is over the 20 MB attachment limit.`
          : `${oversize.length} files are over the 20 MB attachment limit.`,
      )
    const known = new Set(files.map((item) => item.id))
    const fresh: { id: string; file: File }[] = []
    for (const file of list) {
      const id = `${file.name}-${file.size}-${file.lastModified}`
      if (file.size > MAX_FILE_BYTES || known.has(id)) continue
      known.add(id)
      fresh.push({ id, file })
    }
    const room = Math.max(0, MAX_FILES - files.length)
    if (fresh.length > room)
      toast.warning(`Up to ${MAX_FILES} files per question. The first ${MAX_FILES} are attached.`)
    const kept = fresh.slice(0, room).map((item) => {
      if (!item.file.type.startsWith('image/')) return item
      const preview = URL.createObjectURL(item.file)
      previews.current.add(preview)
      return { ...item, preview }
    })
    if (kept.length > 0) setFiles([...files, ...kept])
  }
  const send = (text: string) => {
    setAsking(true)
    void prepared
      .claim()
      .then((session) =>
        askInChat(
          text,
          files.map((item) => item.file),
          shown?.find((starter) => starter.label === text)?.about,
          false,
          session,
        ),
      )
      .then((sent) => {
        if (!sent) setAsking(false)
      })
  }
  const generic = useQuery({
    queryKey: ['home-dashboard', 'suggestions'],
    queryFn: client.suggestions,
    staleTime: 5 * 60_000,
  })
  const pins = useLivePins(client)
  const chats = useQuery({
    queryKey: RAIL_SESSIONS_KEY,
    queryFn: client.recentChats,
    select: (rows) => rows.filter(isResumableChat),
  })
  const starters = pickStarters({
    pins: pins.pins,
    results: agentResults(summary.schedules),
    chats: chats.data ?? [],
    day,
    generic: generic.data ?? [],
  })
  const waiting =
    !pins.listed || chats.isPending || (generic.isPending && starters.length < PROMPTS_SHOWN)
  const shown = waiting ? null : starters
  return (
    <div ref={box} className="tw:contents">
      <AskBar
        glowOnHover={column}
        label={`Ask ${brand}`}
        placeholder={`Ask ${brand} anything…`}
        value={value}
        onChange={(next) => {
          setValue(next)
          if (next.trim()) prepared.warm()
        }}
        onSend={send}
        asking={asking}
        suggestions={shown ?? []}
        suggestionsLoading={shown ? 0 : PROMPTS_SHOWN}
        addMenu={TOOLS.map(({ id, label, icon, startsGroup }) => ({
          id,
          label,
          icon,
          startsGroup,
          accept: id === 'upload' ? UPLOAD_ACCEPT : undefined,
          onSelect: () => {
            if (id !== 'upload')
              openChatTool(
                id,
                value,
                files.map((item) => item.file),
              )
          },
        }))}
        attachments={files.map((item) => ({
          id: item.id,
          name: item.file.name,
          size: item.file.size,
          type: item.file.type,
          previewUrl: item.preview,
        }))}
        onFiles={addFiles}
        onRemoveAttachment={(id) =>
          setFiles((current) =>
            current.filter((item) => {
              if (item.id === id && item.preview) {
                URL.revokeObjectURL(item.preview)
                previews.current.delete(item.preview)
              }
              return item.id !== id
            }),
          )
        }
      />
    </div>
  )
}
