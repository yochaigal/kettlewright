
const toggleDarkMode = () => {
  document.body.classList.toggle("dark-mode");
  const isDarkMode = document.body.classList.contains("dark-mode");
  localStorage.setItem("darkMode", isDarkMode);
};

const applyDarkMode = () => {
  if (window.location.href.endsWith("/print/")) {
    document.body.classList.remove("dark-mode");
    return;
  }

  if (localStorage.getItem("darkMode") === "true") {
    document.body.classList.add("dark-mode");
  } else {
    document.body.classList.remove("dark-mode");
  }
};

// Every modal closes the same way: its × (top right), Escape, or its backdrop. A native <dialog> closes itself;
// a modal HTMX loads into #modal-anchor (inventory, Marketplace, Drop) or #dialog-anchor (creation) closes
// through its own Cancel (which reloads what is around it), else it is cleared.
function kwCloseModal(from) {
  const dialog = from.closest("dialog");
  if (dialog) return dialog.close();
  const card = from.closest(".modal-card") || from.querySelector?.(".modal-card");
  const cancel = card?.querySelector(".inventory-modal-cancel-button, [data-modal-cancel]");
  if (cancel) return cancel.click();
  const anchor = from.closest("#modal-anchor, #dialog-anchor");
  if (anchor) anchor.innerHTML = "";
}

// Captured, before the inventory's own key and click handling (slot moves, drag) can stop them.
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape" || document.querySelector("dialog[open], .swal2-container")) return;
  const card = document.querySelector("#modal-anchor .modal-card, #dialog-anchor .modal-card");
  if (card) kwCloseModal(card);
}, true);

document.addEventListener("click", (event) => {
  if (event.target.matches?.(":is(#modal-anchor, #dialog-anchor) .modal-background")) {
    const card = event.target.parentElement.querySelector(".modal-card");
    if (card) kwCloseModal(card);
  }
}, true);
