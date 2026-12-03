(() => {
  const disclosure = document.getElementById("session-exit");
  if (!disclosure || typeof HTMLDialogElement === "undefined" ||
      typeof HTMLDialogElement.prototype.showModal !== "function") return;

  const prompt = disclosure.querySelector(".logout-prompt");
  const cancel = prompt.querySelector("[data-cancel-logout]");
  const trigger = document.createElement("button");
  trigger.type = "button";
  trigger.className = disclosure.querySelector("summary").className;
  trigger.textContent = disclosure.querySelector(".exit-label").textContent;
  trigger.setAttribute("aria-haspopup", "dialog");

  const dialog = document.createElement("dialog");
  dialog.className = "logout-dialog";
  dialog.setAttribute("aria-labelledby", "logout-heading");
  dialog.setAttribute("aria-describedby", "logout-description");
  cancel.hidden = false;
  cancel.autofocus = true;
  dialog.append(prompt);
  document.body.append(dialog);
  disclosure.replaceWith(trigger);

  trigger.addEventListener("click", () => dialog.showModal());
  cancel.addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => trigger.focus({preventScroll: true}));
})();
