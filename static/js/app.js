document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("form[data-prevent-duplicate]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      if (form.dataset.confirmDelete && !window.confirm(form.dataset.confirmDelete)) {
        event.preventDefault();
        return;
      }
      if (form.dataset.submitting === "true") {
        event.preventDefault();
        return;
      }
      form.dataset.submitting = "true";
      form.querySelectorAll('button[type="submit"]').forEach((button) => {
        button.disabled = true;
        if (button.dataset.submittingLabel) button.textContent = button.dataset.submittingLabel;
      });
    });
  });

  const copyButton = document.querySelector("[data-copy-email]");
  const emailBody = document.getElementById("email-body");
  if (!copyButton || !emailBody) return;
  copyButton.addEventListener("click", async () => {
    if (!navigator.clipboard || !window.isSecureContext) {
      copyButton.textContent = "Copy unavailable in this browser";
      return;
    }
    try {
      await navigator.clipboard.writeText(emailBody.innerText);
      copyButton.textContent = "Copied";
    } catch (_error) {
      copyButton.textContent = "Copy unavailable in this browser";
    }
  });
});

