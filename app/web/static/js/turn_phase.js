export const ENDS_PHASE = new Set([
  "token",
  "tool_call",
  "tool_result",
  "assistant_message",
  "done",
  "cancelled",
  "error",
]);

export function bareToolName(toolName) {
  if (!toolName) return "";
  return toolName.includes("__") ? toolName.slice(toolName.lastIndexOf("__") + 2) : toolName;
}

export const TURN_PHASE_LABELS = {
  starting: () => "Getting the agent ready…",
  thinking: () => "",
  tool_input: (tool) => "Preparing " + (bareToolName(tool) || "tool") + "…",
};

export function turnPhaseLabel(phase) {
  const label = phase && TURN_PHASE_LABELS[phase.kind];
  return label ? label(phase.tool) : "";
}

export function nextTurnPhase(phase, frame) {
  if (frame.type === "status") return frame;
  return ENDS_PHASE.has(frame.type) ? null : phase;
}
