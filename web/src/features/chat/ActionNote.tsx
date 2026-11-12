export const ActionNote = ({ label, agent }: { label: string; agent: string }) => (
  <p className="tw:m-0 tw:text-sm">
    <span className="tw:text-muted-foreground">Task proposed by the report author: </span>
    <span>{`“${label}”${agent ? ` · Agent: ${agent}` : ''}. Review and edit it, then press Send.`}</span>
  </p>
)
