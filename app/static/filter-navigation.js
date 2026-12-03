// Aggiorna la dashboard senza una navigazione completa, mantenendo lo scroll.
(() => {
  let activeRequest = null;
  let renderedSearch = window.location.search;
  const renderedMarkup = new WeakMap();
  const fragments = (main) => new Map(
    [...main.querySelectorAll("[data-dashboard-part]")]
      .map((part) => [part.dataset.dashboardPart, part])
  );

  // Snapshot the server markup before the menus and map add their live state.
  const initialMain = document.querySelector("main.container");
  if (initialMain) fragments(initialMain).forEach((part) => {
    renderedMarkup.set(part, part.innerHTML);
  });

  const updateDashboard = async (url, addToHistory = true) => {
    if (activeRequest) activeRequest.abort();
    const controller = new AbortController();
    activeRequest = controller;
    const currentMain = document.querySelector("main.container");
    if (currentMain) currentMain.setAttribute("aria-busy", "true");

    try {
      const response = await fetch(url, {
        signal: controller.signal,
        headers: { Accept: "text/html" }
      });
      if (!response.ok && response.status !== 422) throw new Error("Impossibile aggiornare i filtri");

      const html = new DOMParser().parseFromString(await response.text(), "text/html");
      const nextMain = html.querySelector("main.container");
      if (!nextMain || !currentMain) throw new Error("Dashboard non disponibile");
      if (activeRequest !== controller) return;

      const scrollPosition = window.scrollY;
      const before = fragments(currentMain);
      const after = fragments(nextMain);
      if (!before.size || before.size !== after.size ||
          [...after.keys()].some((name) => !before.has(name))) {
        throw new Error("Sezioni della dashboard non disponibili");
      }
      const focused = document.activeElement;
      const changed = [];
      let newFocus = null;
      after.forEach((next, name) => {
        const current = before.get(name);
        const markup = next.innerHTML;
        if (renderedMarkup.get(current) === markup) return;
        if (current.contains(focused)) {
          const id = focused.id;
          if (id) newFocus = [...next.querySelectorAll("[id]")].find((node) => node.id === id);
          if (!newFocus && name === "filters") {
            const control = focused.closest("[data-filter-name]");
            const replacement = [...next.querySelectorAll("[data-filter-name]")]
              .find((node) => node.dataset.filterName === control?.dataset.filterName);
            newFocus = replacement?.querySelector("[data-multi-trigger]") ||
              next.querySelector('button[type="submit"]');
          }
        }
        current.replaceWith(next);
        renderedMarkup.set(next, markup);
        changed.push(next);
      });
      const targetUrl = new URL(url, window.location.href);
      const invalidYear = currentMain.querySelector('.filter-period input[aria-invalid="true"]');
      if (invalidYear) targetUrl.hash = "";
      if (addToHistory) history.pushState({ dashboard: true }, "", targetUrl);
      renderedSearch = targetUrl.search;

      // Initialise only replaced fragments. Retain open menus and map state
      // when their server markup has not changed (for example on pagination).
      changed.flatMap((part) => [...part.querySelectorAll("script")]).forEach((oldScript) => {
        const script = document.createElement("script");
        script.textContent = oldScript.textContent;
        oldScript.replaceWith(script);
      });
      const results = addToHistory && targetUrl.hash === "#elenco-documenti"
        ? document.getElementById("elenco-documenti") : null;
      const focusTarget = (addToHistory && invalidYear) || results || newFocus;
      if (focusTarget?.getClientRects().length) focusTarget.focus({ preventScroll: true });
      if (addToHistory && invalidYear) invalidYear.closest(".field").scrollIntoView({ block: "nearest" });
      else if (results) results.scrollIntoView({ block: "start" });
      else window.scrollTo(0, scrollPosition);
    } catch (error) {
      if (error.name !== "AbortError") window.location.assign(url);
    } finally {
      if (activeRequest === controller) {
        activeRequest = null;
        document.querySelector("main.container")?.removeAttribute("aria-busy");
      }
    }
  };

  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (!form.matches(".filter-form, [data-results-navigation]")) return;
    event.preventDefault();

    const params = new URLSearchParams(new FormData(form));
    form.querySelectorAll("[data-multiselect]").forEach((control) => {
      if (control.dataset.remoteUrl) {
        // Checked remote results are a subset, even when all downloaded rows
        // are checked. Only an explicit full-catalogue selection means Tutti.
        if (control.dataset.remoteAllSelected === "true") params.delete(control.dataset.filterName);
        return;
      }
      const checkboxes = [...control.querySelectorAll("[data-multi-checkbox]")];
      // A selection of every parameter, matrix or fund type still excludes missing data.
      if (["region", "province"].includes(control.dataset.filterName) &&
          checkboxes.length && checkboxes.every((input) => input.checked)) {
        params.delete(control.dataset.filterName);
      }
    });
    const url = new URL(form.action);
    url.search = params.toString();
    updateDashboard(url.href);
  });

  document.addEventListener("click", (event) => {
    const link = event.target.closest?.("a[data-preserve-scroll]");
    if (!link || event.button !== 0 || event.metaKey || event.ctrlKey ||
        event.shiftKey || event.altKey || link.target === "_blank") return;
    event.preventDefault();
    updateDashboard(link.href);
  });

  document.addEventListener("atlante:navigate", (event) => {
    updateDashboard(new URL(event.detail.url, window.location.href).href);
  });

  window.addEventListener("popstate", () => {
    if ((activeRequest || renderedSearch !== window.location.search) && document.querySelector(".filter-form")) {
      updateDashboard(window.location.href, false);
    }
  });
})();
