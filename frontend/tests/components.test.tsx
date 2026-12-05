import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { AnswerText, CitationCard, SyntheticBadge, TraceLink } from "@/components/ui";
import type { Citation } from "@/lib/types";

const cite: Citation = {
  id: "S1", entity_id: "e-1", title: "Obtain vendor sandbox credentials", entity_type: "WorkItem", key: "APP-102",
  source_type: "local", source_name: "Northwind (synthetic)", source_url: "https://acme.atlassian.net/browse/APP-102",
  is_synthetic: true, snippet: "Waiting on Legal to approve the DPA.",
};

describe("AnswerText", () => {
  it("renders valid markers as links to citation cards and hides unknown ones", () => {
    render(<AnswerText answer="Legal is blocking it [S1][S7]." citations={[cite]} />);
    const chip = screen.getByRole("link", { name: "Citation S1" });
    expect(chip).toHaveAttribute("href", "#cite-S1");
    expect(screen.queryByText("S7")).toBeNull();
    expect(screen.getByText(/Legal is blocking it/)).toBeInTheDocument();
  });
});

describe("CitationCard", () => {
  it("shows title with key, type, source, synthetic label, snippet and links", () => {
    render(<CitationCard c={cite} />);
    expect(screen.getByRole("link", { name: /APP-102 · Obtain vendor sandbox credentials/ })).toHaveAttribute("href", "/entities/e-1");
    expect(screen.getByText("WorkItem")).toBeInTheDocument();
    expect(screen.getByText("Synthetic sample data")).toBeInTheDocument();
    expect(screen.getByText("Waiting on Legal to approve the DPA.")).toBeInTheDocument();
    const external = screen.getByRole("link", { name: /Open source/ });
    expect(external).toHaveAttribute("rel", "noopener noreferrer");
  });
});

describe("small components", () => {
  it("SyntheticBadge can be hidden", () => {
    const { container } = render(<SyntheticBadge show={false} />);
    expect(container).toBeEmptyDOMElement();
  });
  it("TraceLink links to the trace viewer or renders nothing", () => {
    const { rerender } = render(<TraceLink traceId="abc" />);
    expect(screen.getByRole("link", { name: "View trace" })).toHaveAttribute("href", "/traces/abc");
    rerender(<TraceLink traceId={null} />);
    expect(screen.queryByRole("link")).toBeNull();
  });
});
