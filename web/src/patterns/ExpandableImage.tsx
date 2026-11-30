import { Modal } from '@keboola/design'
import type { CSSProperties } from 'react'
import './patterns.css'

export interface ExpandableImageProps {
  src: string
  fullSrc?: string
  alt: string
  title?: string
  className?: string
  style?: CSSProperties
  width?: number
  height?: number
  loading?: 'lazy' | 'eager'
  onError?: () => void
}

export function ExpandableImage({
  src,
  fullSrc,
  alt,
  title,
  className,
  style,
  width,
  height,
  loading,
  onError,
}: ExpandableImageProps) {
  const name = alt.trim() || 'image'
  return (
    <Modal>
      <Modal.Trigger asChild>
        <button
          type="button"
          className="expandable-image"
          aria-label={'View ' + name + ' at full size'}
        >
          <img
            src={src}
            alt={alt}
            title={title}
            className={className}
            style={style}
            width={width}
            height={height}
            loading={loading}
            decoding={loading === 'lazy' ? 'async' : undefined}
            onError={onError}
          />
        </button>
      </Modal.Trigger>
      <Modal.Content className="expandable-image__dialog" aria-describedby={undefined}>
        <Modal.Header>
          <span className="expandable-image__name" title={name}>
            {name}
          </span>
        </Modal.Header>
        <Modal.Body>
          <img src={fullSrc ?? src} alt={alt} className="expandable-image__full" />
        </Modal.Body>
      </Modal.Content>
    </Modal>
  )
}
