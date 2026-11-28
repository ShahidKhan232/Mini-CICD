const form = document.querySelector("#pipeline-form");

if (form) {
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = document.querySelector("#run-button");
    const message = document.querySelector("#form-message");
    const payload = {
      repository_url: document.querySelector("#repository-url").value,
      revision: document.querySelector("#revision").value,
      allow_host_execution: document.querySelector("#trust-repository")?.checked ?? false,
    };
    button.disabled = true;
    message.className = "message";
    message.textContent = "Queueing pipeline…";
    try {
      const response = await fetch("/api/pipelines/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || "Could not start the pipeline.");
      message.className = "message success";
      message.textContent = `Run ${result.run_id} queued. Opening report…`;
      window.location.assign(result.url);
    } catch (error) {
      message.className = "message error";
      message.textContent = error.message;
      button.disabled = false;
    }
  });
}

document.querySelectorAll("[data-copy-checksum]").forEach((button) => {
  button.addEventListener("click", async () => {
    const checksum = document.querySelector("#checksum")?.textContent?.trim();
    if (!checksum) return;
    try {
      await navigator.clipboard.writeText(checksum);
      button.textContent = "Copied";
    } catch {
      button.textContent = "Copy unavailable";
    }
  });
});

const liveRun = document.body.dataset.liveRun;
if (liveRun) {
  window.setTimeout(() => window.location.reload(), 2500);
}
