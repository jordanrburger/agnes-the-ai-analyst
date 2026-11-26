import { useEffect, useRef, useState } from 'react'
import {
  takeHomeAsk,
  takeHomeFiles,
  takeHomeTool,
  type HomeAsk,
  type HomeTool,
} from '../../patterns/askHandoff'
import { toast } from '../../patterns/toast'
import type { HomeAbout } from './composerContext'
import { startsWithQuestion, withLinkedQuestion } from './linkedQuestion'

export const HOME_FILES_MISSING_COPY = 'The files from Home did not arrive. Attach them again here.'
export const HOME_FILES_PARTIAL_COPY =
  'Some files from Home could not be attached. Attach the rest here.'

export type HomeFilesShortfall = 'none' | 'missing' | 'partial'

export const homeFilesShortfall = (added: number, expected: number): HomeFilesShortfall => {
  if (added >= expected) return 'none'
  return added === 0 ? 'missing' : 'partial'
}

const SHORTFALL_COPY = {
  missing: HOME_FILES_MISSING_COPY,
  partial: HOME_FILES_PARTIAL_COPY,
} as const

export const seededDraft = (question: string, draft: string) =>
  startsWithQuestion(draft, question) ? null : withLinkedQuestion(question, draft)

export const handoffSends = (ask: HomeAsk | null, chatId: string | null, draft: string) => {
  if (!ask || ask.draft) return false
  const handedOff = ask.session != null && ask.session === chatId
  return (chatId === null || handedOff) && (draft === '' || ask.send)
}

export const handoffQuestion = (ask: HomeAsk | null, chatId: string | null, draft: string) =>
  ask && ask.text && handoffSends(ask, chatId, draft) ? ask.text : null

export interface BootHandoffsOptions {
  chatId: string | null
  ready: boolean
  question: string | undefined
  holdQuestion: boolean
  value: string
  setValue: (text: string) => void
  setAbout: (about: HomeAbout | null) => void
  addFiles: (files: readonly File[]) => number
  submit: (text: string) => void
  openTool: (tool: HomeTool['tool']) => void
  clearQuestion: () => void
  focus: () => void
  settled: (sending: boolean) => void
}

export const useBootHandoffs = (options: BootHandoffsOptions) => {
  const latest = useRef(options)
  const done = useRef(false)
  const [mountedAt] = useState(() => Date.now())

  useEffect(() => {
    latest.current = options
  })

  const { ready } = options
  useEffect(() => {
    if (!ready || done.current) return
    done.current = true
    const { chatId, question, holdQuestion, value, setValue, setAbout, clearQuestion, focus } =
      latest.current
    const newChat = chatId === null
    if (question && holdQuestion) return latest.current.settled(false)
    if (question) {
      latest.current.settled(false)
      const next = value ? seededDraft(question, value) : question
      if (next !== null) setValue(next)
      focus()
      clearQuestion()
      return
    }
    const ask = takeHomeAsk(mountedAt)
    const autoSend = handoffSends(ask, chatId, value)
    latest.current.settled(autoSend && !!ask?.text)
    if (ask) {
      if (ask.about) setAbout({ about: ask.about, text: ask.text })
      if (ask.text && !autoSend)
        setValue(withLinkedQuestion(ask.draft ? `${ask.text} ` : ask.text, value))
      if (ask.files > 0) {
        void takeHomeFiles(mountedAt, ask.slot).then((files) => {
          const { addFiles, submit } = latest.current
          const added = files.length > 0 ? addFiles(files) : 0
          const shortfall = homeFilesShortfall(added, ask.files)
          if (shortfall !== 'none') toast.warning(SHORTFALL_COPY[shortfall], { timeout: 6000 })
          if (!autoSend) return
          if (ask.text) setValue(ask.text)
          if (added > 0 || ask.text) {
            submit(ask.text)
            setValue('')
          }
        })
      } else if (ask.text && autoSend) {
        latest.current.submit(ask.text)
      }
    }
    if (!newChat) return
    const tool = takeHomeTool()
    if (!tool) return
    if (tool.draft && !value && !ask?.text) setValue(tool.draft)
    latest.current.openTool(tool.tool)
    if (tool.files > 0 && !ask?.files)
      void takeHomeFiles(mountedAt, tool.slot).then((files) => {
        const added = files.length > 0 ? latest.current.addFiles(files) : 0
        const shortfall = homeFilesShortfall(added, tool.files)
        if (shortfall !== 'none') toast.warning(SHORTFALL_COPY[shortfall], { timeout: 6000 })
      })
  }, [ready, mountedAt])
}
