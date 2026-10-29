import { useEffect, useRef } from 'react'

interface Leaving {
  chatId: string | null
  releasable: boolean
}

export const useReleaseEmpty = ({
  chatId,
  releasable,
  release,
}: {
  chatId: string | null
  releasable: boolean
  release: (chatId: string) => void
}) => {
  const current = useRef<Leaving>({ chatId, releasable })
  const releaseRef = useRef(release)

  useEffect(() => {
    releaseRef.current = release
  })

  useEffect(() => {
    const previous = current.current
    if (previous.chatId && previous.chatId !== chatId && previous.releasable) {
      releaseRef.current(previous.chatId)
    }
    current.current = { chatId, releasable }
  }, [chatId, releasable])

  useEffect(
    () => () => {
      const leaving = current.current
      if (leaving.chatId && leaving.releasable) releaseRef.current(leaving.chatId)
    },
    [],
  )
}
