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
      form.querySelectorAll('button[type="submit"]:enabled').forEach((button) => {
        button.dataset.originalLabel = button.textContent;
        button.disabled = true;
        if (button.dataset.submittingLabel) button.textContent = button.dataset.submittingLabel;
      });
    });
  });

  // A browser can restore a submitted form from its back-forward cache.
  window.addEventListener("pageshow", (event) => {
    if (!event.persisted) return;
    document.querySelectorAll('form[data-submitting="true"]').forEach((form) => {
      delete form.dataset.submitting;
      form.querySelectorAll("button[data-original-label]").forEach((button) => {
        button.textContent = button.dataset.originalLabel;
        delete button.dataset.originalLabel;
        button.disabled = false;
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

