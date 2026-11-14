import { useState, type ReactNode } from 'react'

export function OrgChartMark({ avatar, photoUrl }: { avatar?: ReactNode; photoUrl?: string }) {
  const [failed, setFailed] = useState<string | undefined>(undefined)
  if (photoUrl && failed !== photoUrl)
    return (
      <img
        className="org-chart__photo"
        src={photoUrl}
        alt=""
        loading="lazy"
        draggable={false}
        onError={() => setFailed(photoUrl)}
      />
    )
  return <>{avatar}</>
}
