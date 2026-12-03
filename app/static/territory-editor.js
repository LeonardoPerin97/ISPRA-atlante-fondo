(() => {
  const controls = new Map(Array.from(document.querySelectorAll("[data-geo-field]"),
    (field) => [field.dataset.geoField, field]));
  const values = (level) => controls.get(level).querySelector("[data-geo-value]").value.trim();
  const split = (value) => value.split(/[|;,]/).map((item) => item.trim()).filter(Boolean);

  for (const [level, field] of controls) {
    const picker = field.querySelector("[data-geo-picker]");
    const search = field.querySelector("[data-geo-query]");
    const input = field.querySelector("[data-geo-value]");
    const status = field.querySelector("[data-geo-status]");
    const results = field.querySelector("[data-geo-results]");
    let request, timer;

    const load = async () => {
      const controller = new AbortController();
      request = controller;
      const params = new URLSearchParams({ q: search.value.trim() });
      if (level !== "regione") params.set("regioni", values("regione"));
      if (level === "comune") params.set("province", values("provincia"));
      try {
        const response = await fetch(`${field.dataset.geoUrl}?${params}`, { signal: controller.signal });
        if (!response.ok) throw new Error("Ricerca non disponibile");
        const data = await response.json();
        if (controller.signal.aborted) return;
        if (data.scope_incomplete) {
          status.textContent = "Verifica le aree indicate nei livelli superiori.";
          return;
        }
        const selected = new Set(split(input.value).map((item) => item.toLocaleLowerCase()));
        const options = data.items.filter((item) => !selected.has(item.value.toLocaleLowerCase()));
        status.textContent = options.length ? "" : "Nessun altro territorio trovato.";
        for (const option of options) {
          const row = document.createElement("li");
          const button = document.createElement("button");
          button.type = "button";
          button.textContent = option.label;
          button.addEventListener("click", () => {
            input.value = [...split(input.value), option.value].join(" | ");
            input.dispatchEvent(new Event("input", { bubbles: true }));
            input.focus();
            picker.open = false;
            search.value = "";
          });
          row.append(button);
          results.append(row);
        }
      } catch (error) {
        if (!controller.signal.aborted) status.textContent = "Anagrafica momentaneamente non disponibile.";
      }
    };

    const refresh = () => {
      clearTimeout(timer);
      request?.abort();
      results.replaceChildren();
      status.textContent = "";
      if (picker.open) {
        status.textContent = "Caricamento…";
        timer = setTimeout(load, 150);
      }
    };
    search.addEventListener("input", refresh);
    search.addEventListener("keydown", (event) => {
      if (event.key === "Enter") event.preventDefault();
    });
    picker.addEventListener("toggle", () => {
      if (picker.open) search.focus();
      refresh();
    });
    for (const parent of ["regione", "provincia"]) {
      if (parent === level) break;
      controls.get(parent).querySelector("[data-geo-value]").addEventListener("input", refresh);
    }
    picker.hidden = false;
  }
})();
