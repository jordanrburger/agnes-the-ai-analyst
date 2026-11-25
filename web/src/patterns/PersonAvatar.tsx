import { Avatar } from '@keboola/design'
import { useEffect, useState, type ComponentProps, type CSSProperties } from 'react'
import { readBootstrap } from '../bootstrap'
import { AGENT_COLORS, identityFor, type IdentityColor } from './identityColors'
import './PersonAvatar.css'

export interface PersonAvatarUser {
  name?: string | null
  email?: string | null
  picture?: string | null
}

export type PersonAvatarProps = Omit<ComponentProps<'span'>, 'children'> & {
  user: PersonAvatarUser
  size?: number
}

const TWO_LETTERS_FROM = 20

function words(user: PersonAvatarUser): string[] {
  const name = (user.name ?? '').trim()
  const source = name && !name.includes('@') ? name : ((user.email ?? name).split('@')[0] ?? '')
  return source
    .split(/[\s._\-+]+/)
    .map((part) => part.replace(/[^\p{L}\p{N}]/gu, ''))
    .filter(Boolean)
}

export function personInitials(user: PersonAvatarUser, size = 32): string {
  const parts = words(user)
  const first = parts[0]
  if (!first) return '?'
  const head = Array.from(first)[0]!.toLocaleUpperCase()
  if (size < TWO_LETTERS_FROM) return head
  const last = parts.length > 1 ? parts[parts.length - 1]! : null
  const tail = last ? Array.from(last)[0]! : (Array.from(first)[1] ?? '')
  return (head + tail.toLocaleUpperCase()).trim()
}

export function personSeed(user: PersonAvatarUser): string {
  return (user.email || user.name || '').trim().toLowerCase()
}

export function personColor(user: PersonAvatarUser): IdentityColor {
  return identityFor(personSeed(user), AGENT_COLORS)
}

let initialsSwitch: boolean | undefined

export function initialsAvatarsOn(): boolean {
  if (typeof document === 'undefined') return false
  if (initialsSwitch === undefined) {
    try {
      initialsSwitch = readBootstrap().switches?.person_initials_avatars === true
    } catch {
      initialsSwitch = false
    }
  }
  return initialsSwitch
}

async function gravatarUrl(email: string, size: number): Promise<string | null> {
  if (typeof crypto === 'undefined' || !crypto.subtle) return null
  const bytes = new TextEncoder().encode(email.trim().toLowerCase())
  const digest = await crypto.subtle.digest('SHA-256', bytes)
  const hash = Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, '0')).join('')
  return `https://secure.gravatar.com/avatar/${hash}?s=${size * 3}&d=404`
}

function usePhoto(user: PersonAvatarUser, size: number, on: boolean): string | null {
  const [gravatar, setGravatar] = useState<string | null>(null)
  const email = on && user.email?.includes('@') ? user.email : null
  useEffect(() => {
    if (user.picture || !email) {
      setGravatar(null)
      return
    }
    let live = true
    gravatarUrl(email, size)
      .then((url) => live && setGravatar(url))
      .catch(() => live && setGravatar(null))
    return () => {
      live = false
    }
  }, [email, size, user.picture])
  return user.picture || gravatar
}

export function PersonAvatar({ user, size = 32, className, style, ...rest }: PersonAvatarProps) {
  const on = initialsAvatarsOn()
  const color = personColor(user)
  const photo = usePhoto(user, size, on)
  const [shown, setShown] = useState<string | null>(null)
  if (!on && !user.picture)
    return (
      <Avatar
        {...rest}
        className={className}
        style={style}
        user={{ name: user.name ?? undefined, email: user.email ?? undefined }}
        size={size}
      />
    )
  const label = rest['aria-hidden'] ? undefined : user.name || user.email || undefined
  return (
    <span
      {...rest}
      role={label ? 'img' : undefined}
      aria-label={label}
      className={['person-avatar', className].filter(Boolean).join(' ')}
      data-size={size < TWO_LETTERS_FROM ? 'xs' : undefined}
      style={
        {
          '--pa-size': `${size}px`,
          '--pa-main': color.main,
          '--pa-ink': color.ink,
          '--pa-ink-dark': color.inkDark,
          ...style,
        } as CSSProperties
      }
    >
      <span aria-hidden className="person-avatar__initials">
        {personInitials(user, size)}
      </span>
      {photo && (
        <img
          alt=""
          src={photo}
          className="person-avatar__photo"
          data-loaded={shown === photo ? '' : undefined}
          loading="lazy"
          decoding="async"
          referrerPolicy="no-referrer"
          onLoad={() => setShown(photo)}
          onError={() => setShown(null)}
        />
      )}
    </span>
  )
}
