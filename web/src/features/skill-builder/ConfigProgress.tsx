export function ConfigProgress({ lead, text }: { lead: string; text: string }) {
  return (
    <p className="builder-shell__progress tw:flex tw:flex-wrap tw:gap-x-2">
      <strong>{lead}</strong>
      <span>{text}</span>
    </p>
  )
}
