export function SyncResultBody({ ok, text }: { ok: boolean; text: string }) {
  return (
    <pre
      style={{
        margin: 0,
        padding: 12,
        whiteSpace: 'pre-wrap',
        wordBreak: 'break-word',
        fontFamily: 'var(--ds-font-mono)',
        fontSize: 12,
        borderRadius: 6,
        background: 'var(--ds-surface-sunken)',
        color: ok ? 'var(--ds-text-primary)' : 'var(--ds-accent-danger-ink)',
      }}
    >
      {text}
    </pre>
  )
}
