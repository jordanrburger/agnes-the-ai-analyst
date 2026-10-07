(function () {
  const LABELS = {
    pending: "Converting to PDF",
    ready: "Converted to PDF",
    failed: "PDF conversion failed",
    refused: "Not converted to PDF",
    unavailable: "PDF conversion unavailable",
  };

  function render(status) {
    const label = LABELS[status];
    if (!label) return null;
    const badge = document.createElement("span");
    badge.className = "cloud-chat-conversion-badge";
    badge.dataset.conversion = status;
    badge.textContent = label;
    return badge;
  }

  function needsPolling(item) {
    return Boolean(item && item.uploadId && item.conversion === "pending");
  }

  window.ChatConversionBadge = { render, needsPolling };
})();
