import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ChatThreadHeader } from "./ChatThread";

describe("ChatThreadHeader", () => {
  it("opens the agent panel from the title when given a handler", async () => {
    const onTitleClick = vi.fn();
    render(
      <ChatThreadHeader
        title="Scout"
        chip={null}
        onTitleClick={onTitleClick}
        openTitleLabel="Open the Scout agent panel"
      />,
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Open the Scout agent panel" }),
    );
    expect(onTitleClick).toHaveBeenCalledOnce();
  });

  it("keeps the title plain without a handler", () => {
    render(<ChatThreadHeader title="Scout" chip={null} />);
    expect(screen.queryByRole("button")).toBeNull();
  });
});
