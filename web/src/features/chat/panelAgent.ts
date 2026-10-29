export const resolvePanelAgent = ({
  threadAgentId,
  embeddedAgentId,
  isDefault,
  agentDeleted,
  artifactBound,
}: {
  threadAgentId: string | undefined;
  embeddedAgentId: string | undefined;
  isDefault: boolean;
  agentDeleted: boolean;
  artifactBound: boolean;
}): string | null => {
  const agentId = threadAgentId ?? embeddedAgentId;
  return agentId && !isDefault && !agentDeleted && !artifactBound
    ? agentId
    : null;
};
