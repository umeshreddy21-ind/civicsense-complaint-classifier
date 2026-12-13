document.addEventListener("DOMContentLoaded", () => {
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
