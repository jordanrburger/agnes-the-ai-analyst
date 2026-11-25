import { useCallback, useEffect, useRef, useState } from 'react'
import { toast } from '../../patterns/toast'
import type { SessionRow } from './api'
import { isArtifactBound } from './agentIdentity'
import { CANNOT_SHOW, targetFrom, type DockSource } from './artifactTarget'
import { publishedVersion } from './artifactStrip'
import type { ConversationArtifact } from './model'
import type { ArtifactDock } from './useArtifactDock'
import type { SidePane } from './useSidePane'

interface Version {
  chatId: string
  version: number
}

export interface DiscussSubjectOptions {
  chatId: string | null
  row: SessionRow | undefined
  createdSubject?: SessionRow['subject']
  readerOrigin: string
  dock: ArtifactDock
  sidePane: SidePane
  artifacts: readonly ConversationArtifact[]
  turnInFlight: boolean
  clearSelection: () => void
}

export const useDiscussSubject = ({
  chatId,
  row,
  createdSubject,
  readerOrigin,
  dock,
  sidePane,
  artifacts,
  turnInFlight,
  clearSelection,
}: DiscussSubjectOptions) => {
  const [pinned, setPinned] = useState<Version | null>(null)
  const [published, setPublished] = useState<Version | null>(null)
  const dockedChat = useRef<string | null>(null)
  const dismissed = useRef(false)
  const previous = useRef<readonly ConversationArtifact[]>([])

  const discuss = isArtifactBound(row)
  const legacy = row?.artifact_chat?.bound === true && !discuss
  const subject = row?.subject?.kind === 'artifact' ? row.subject : null
  const listedSubject = row ? row.subject : createdSubject
  const dataAppSubject = listedSubject?.kind === 'data_app' ? listedSubject : null
  const askedInApp = listedSubject?.kind === 'data_app_ask' ? listedSubject : null
  const pinVersion = pinned && pinned.chatId === chatId ? pinned.version : null
  const publishedFor = published && published.chatId === chatId ? published.version : null
  const shownVersion = pinVersion ?? publishedFor ?? subject?.version ?? null
  const subjectTarget = subject
    ? targetFrom({ url: subject.url, version: shownVersion, title: subject.title }, readerOrigin)
    : null
  const dockAvailable = readerOrigin !== '' && discuss
  const paneOpen = sidePane.isOpen('artifact')

  const showBeside = useCallback(
    (item: DockSource) => {
      if (!dockAvailable) return
      const target = targetFrom(item, readerOrigin)
      if (!target) {
        toast.warning(CANNOT_SHOW)
        return
      }
      dismissed.current = false
      sidePane.open('artifact')
      void dock.show(target)
    },
    [dockAvailable, readerOrigin, sidePane, dock],
  )

  const live = useRef({
    subjectTarget,
    showBeside,
    dock,
    sidePane,
    chatId,
    dockAvailable,
    subject,
    publishedFor,
    pinVersion,
    readerOrigin,
    turnInFlight,
  })

  useEffect(() => {
    live.current = {
      subjectTarget,
      showBeside,
      dock,
      sidePane,
      chatId,
      dockAvailable,
      subject,
      publishedFor,
      pinVersion,
      readerOrigin,
      turnInFlight,
    }
  })

  const hasSubject = subject !== null

  useEffect(() => {
    const current = live.current
    if (!dockAvailable || !hasSubject) {
      if (dockedChat.current !== null || current.dock.target) {
        dockedChat.current = null
        dismissed.current = false
        current.dock.hide()
        current.sidePane.close('artifact')
      }
      return
    }
    if (dockedChat.current === chatId) return
    dockedChat.current = chatId
    dismissed.current = false
    current.sidePane.open('artifact')
    void current.dock.show(current.subjectTarget)
  }, [chatId, dockAvailable, hasSubject])

  useEffect(() => {
    const before = previous.current
    previous.current = artifacts
    const now = live.current
    if (!now.turnInFlight || !now.dockAvailable || !now.subject || !now.chatId) return
    const base = targetFrom(
      {
        url: now.subject.url,
        version: now.publishedFor ?? now.subject.version,
        title: now.subject.title,
      },
      now.readerOrigin,
    )
    if (!base) return
    const version = publishedVersion(artifacts, before, base)
    if (version === null) return
    setPublished({ chatId: now.chatId, version })
    if (now.pinVersion === null && !dismissed.current) now.showBeside({ ...base, version })
  }, [artifacts])

  const hideDock = useCallback(() => {
    dismissed.current = true
    clearSelection()
    sidePane.close('artifact')
  }, [clearSelection, sidePane])

  const reopen = useCallback(() => {
    const target = dock.target ?? subjectTarget
    if (target) showBeside(target)
  }, [dock.target, subjectTarget, showBeside])

  const pin = useCallback((id: string, version: number) => setPinned({ chatId: id, version }), [])

  return {
    subject,
    dataAppSubject,
    askedInApp,
    discuss,
    legacy,
    dockAvailable,
    paneOpen,
    shownVersion,
    subjectTarget,
    showBeside,
    hideDock,
    reopen,
    pin,
  }
}
