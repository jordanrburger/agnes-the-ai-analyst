import { describe, expect, it } from "vitest";
import { resolvePanelAgent } from "./panelAgent";

const base = {
  threadAgentId: undefined,
  embeddedAgentId: undefined,
  isDefault: false,
  agentDeleted: false,
  artifactBound: false,
};

describe("resolvePanelAgent", () => {
  it("falls back to the embedded agent before a conversation exists", () => {
    expect(resolvePanelAgent({ ...base, embeddedAgentId: "a1" })).toBe("a1");
  });

  it("prefers the conversation agent once one exists", () => {
    expect(
      resolvePanelAgent({
        ...base,
        threadAgentId: "a2",
        embeddedAgentId: "a1",
      }),
    ).toBe("a2");
  });

  it("has no panel on standalone chat without an agent", () => {
    expect(resolvePanelAgent(base)).toBeNull();
  });

  it("has no panel for the default agent, a deleted agent or an artifact chat", () => {
    expect(
      resolvePanelAgent({ ...base, embeddedAgentId: "a1", isDefault: true }),
    ).toBeNull();
    expect(
      resolvePanelAgent({ ...base, embeddedAgentId: "a1", agentDeleted: true }),
    ).toBeNull();
    expect(
      resolvePanelAgent({
        ...base,
        embeddedAgentId: "a1",
        artifactBound: true,
      }),
    ).toBeNull();
  });
});
