// Gli stessi menu, con ricerca paginata dei soli comuni richiesti.
(() => {
  const insideBranch = (area, scope) =>
    (!scope.region.length || scope.region.includes(area.regionCode)) &&
    (!scope.province.length || scope.province.includes(area.parentCode));

  const choiceFor = (row) => ({
    label: row.querySelector("span").textContent,
    regionCode: row.dataset.regionCode,
    parentCode: row.dataset.parentCode,
  });

  const installMunicipalitySearch = (control, updateControl, lifetime, readScope) => {
    const search = control.querySelector("[data-multi-search]");
    const options = control.querySelector("[data-multi-options]");
    const message = control.querySelector("[data-multi-empty]");
    const selectAll = control.querySelector("[data-multi-select-all]");
    const selected = new Map([...control.querySelectorAll("[data-multi-checkbox]:checked")]
      .map((input) => [input.value, choiceFor(input.closest("[data-multi-option]"))]));
    let scope = readScope();
    let results = new Map();
    let total = 0;
    let started = false;
    let busy = false;
    let request = null;
    let timer = null;
    let generation = 0;

    const cancel = () => {
      generation += 1;
      request?.abort();
      clearTimeout(timer);
      busy = false;
      selectAll.disabled = false;
      options.removeAttribute("aria-busy");
    };
    lifetime.addEventListener("abort", cancel, { once: true });

    const showMessage = (text) => {
      message.textContent = text;
      message.hidden = false;
    };

    const render = (resetScroll = false) => {
      const choices = new Map([...selected, ...results]);
      const existing = new Map([...control.querySelectorAll("[data-multi-option]")]
        .map((row) => [row.querySelector("input").value, row]));
      existing.forEach((row, code) => { if (!choices.has(code)) row.remove(); });
      choices.forEach((item, code) => {
        let row = existing.get(code);
        if (!row) {
          row = document.createElement("label");
          row.className = "multi-select-option";
          row.dataset.multiOption = "";
          row.dataset.optionLabel = item.label.toLocaleLowerCase();
          if (item.regionCode) row.dataset.regionCode = item.regionCode;
          if (item.parentCode) row.dataset.parentCode = item.parentCode;
          const input = document.createElement("input");
          input.type = "checkbox";
          input.name = "municipality";
          input.value = code;
          input.dataset.multiCheckbox = "";
          const span = document.createElement("span");
          span.textContent = item.label;
          row.append(input, span);
          options.insertBefore(row, message);
        }
        row.querySelector("input").checked = selected.has(code);
        row.hidden = false;
      });
      if (resetScroll) options.scrollTop = 0;
      showMessage(total === 0 ? "Nessun valore trovato."
        : `${results.size} di ${total} risultati.${results.size < total ? " Scorri per caricarne altri." : ""}`);
      updateControl(control);
    };

    const getPage = async (query, offset, signal, limit = 50) => {
      const params = new URLSearchParams({ q: query, offset: String(offset), limit: String(limit) });
      Object.entries(scope).forEach(([level, codes]) => codes.forEach((code) => params.append(level, code)));
      const response = await fetch(`${control.dataset.remoteUrl}?${params}`, {
        signal, headers: { Accept: "application/json" }
      });
      if (!response.ok) throw new Error("Ricerca dei comuni non disponibile");
      return response.json();
    };

    const addPage = (choices, items) => items.forEach((item) => choices.set(item.code, {
      label: item.label, regionCode: item.region_code, parentCode: item.parent_code,
    }));

    const load = async (reset = false) => {
      if (busy || (!reset && started && results.size >= total)) return;
      const current = generation;
      const query = search.value.trim();
      request = new AbortController();
      const controller = request;
      busy = true;
      selectAll.disabled = true;
      options.setAttribute("aria-busy", "true");
      showMessage("Caricamento dei comuni…");
      try {
        const page = await getPage(query, reset ? 0 : results.size, controller.signal);
        if (current !== generation || lifetime.aborted || !control.isConnected) return;
        if (reset) results = new Map();
        addPage(results, page.items);
        total = page.total;
        started = true;
        render(reset);
      } catch (error) {
        if (error.name !== "AbortError" && current === generation) {
          showMessage("Ricerca non disponibile. Riprova aprendo il menu o modificando il testo.");
        }
      } finally {
        if (current === generation) {
          busy = false;
          selectAll.disabled = false;
          options.removeAttribute("aria-busy");
        }
      }
    };

    const resetQuery = () => {
      cancel();
      results = new Map();
      started = false;
      total = 0;
      // Preserve selected inputs even while replacing the query results.
      render();
      showMessage("Caricamento dei comuni…");
      timer = setTimeout(() => load(true), 220);
    };

    control.addEventListener("change", (event) => {
      const input = event.target;
      if (!input.matches("[data-multi-checkbox]")) return;
      if (input.checked) selected.set(input.value, choiceFor(input.closest("[data-multi-option]")));
      else selected.delete(input.value);
      control.dataset.remoteAllSelected = "false";
    });
    search.addEventListener("input", resetQuery);
    options.addEventListener("scroll", () => {
      if (options.scrollHeight - options.scrollTop - options.clientHeight < 40) load();
    });
    // Re-open also retries a failed page. No request is made before using the menu.
    control.querySelector("[data-multi-trigger]").addEventListener("click", () => {
      if (!control.querySelector("[data-multi-menu]").hidden) load(!started);
    });

    control.querySelector("[data-multi-clear]").addEventListener("click", () => {
      cancel();
      selected.clear();
      results.clear();
      search.value = "";
      started = false;
      total = 0;
      control.dataset.remoteAllSelected = "false";
      render(true);
      if (!control.querySelector("[data-multi-menu]").hidden) load(true);
    });

    selectAll.addEventListener("click", async () => {
      if (busy) return;
      cancel();
      const current = generation;
      const query = search.value.trim();
      request = new AbortController();
      const controller = request;
      busy = true;
      selectAll.disabled = true;
      options.setAttribute("aria-busy", "true");
      const allMatches = new Map(results);
      let matchTotal = started ? total : Infinity;
      try {
        // Select all matches, not just the first downloaded page. The operation
        // is atomic: an error or a changed query preserves the prior selection.
        while (allMatches.size < matchTotal) {
          showMessage(`Caricamento di tutti i risultati… (${allMatches.size})`);
          const page = await getPage(query, allMatches.size, controller.signal, 100);
          if (current !== generation || lifetime.aborted || !control.isConnected) return;
          matchTotal = page.total;
          if (!page.items.length && allMatches.size < matchTotal) throw new Error("Elenco incompleto");
          const previousSize = allMatches.size;
          addPage(allMatches, page.items);
          if (allMatches.size === previousSize && allMatches.size < matchTotal) throw new Error("Elenco cambiato");
        }
        allMatches.forEach((label, code) => selected.set(code, label));
        results = allMatches;
        total = matchTotal;
        started = true;
        control.dataset.remoteAllSelected = String(!query);
        render();
      } catch (error) {
        if (error.name !== "AbortError" && current === generation) showMessage("Selezione non completata. I comuni selezionati prima restano invariati; riprova.");
      } finally {
        if (current === generation) {
          busy = false;
          selectAll.disabled = false;
          options.removeAttribute("aria-busy");
        }
      }
    });
    showMessage("Apri il menu o scrivi per cercare i comuni.");
    return () => {
      const next = readScope();
      if (JSON.stringify(next) === JSON.stringify(scope)) return 0;
      scope = next;
      const allSelected = control.dataset.remoteAllSelected === "true";
      let removed = 0;
      selected.forEach((item, code) => {
        if (allSelected || !insideBranch(item, scope)) {
          selected.delete(code);
          if (!allSelected) removed += 1;
        }
      });
      cancel();
      results.clear();
      started = false;
      total = 0;
      control.dataset.remoteAllSelected = "false";
      render(true);
      if (!control.querySelector("[data-multi-menu]").hidden) load(true);
      return removed;
    };
  };

  window.atlanteInitializeMenus = () => {
    window.atlanteMenuEvents?.abort();
    const menuEvents = new AbortController();
    window.atlanteMenuEvents = menuEvents;
    const controls = [...document.querySelectorAll("[data-multiselect]")];
    const regional = controls.find((control) => control.dataset.filterName === "region");
    const provincial = controls.find((control) => control.dataset.filterName === "province");
    const selectedCodes = (control) => Array.from(
      control?.querySelectorAll("[data-multi-checkbox]:checked") || [], (input) => input.value
    );
    const scope = () => ({ region: selectedCodes(regional), province: selectedCodes(provincial) });
    let updateMunicipalities = () => 0;
    const closeAll = (except = null) => {
      controls.forEach((control) => {
        if (control === except) return;
        control.querySelector("[data-multi-menu]").hidden = true;
        control.querySelector("[data-multi-trigger]").setAttribute("aria-expanded", "false");
        control.classList.remove("is-open");
      });
    };
    const updateControl = (control) => {
      const checked = [...control.querySelectorAll("[data-multi-checkbox]:checked")];
      const summary = control.querySelector("[data-multi-summary]");
      const count = control.querySelector("[data-multi-count]");
      const selectionText = control.querySelector("[data-multi-selection-text]");
      const labels = checked.map((input) => input.closest("[data-multi-option]").querySelector("span").textContent.trim());
      summary.textContent = checked.length === 0 ? "Tutti" : checked.length === 1 ? labels[0] : `${checked.length} selezionati`;
      count.hidden = checked.length === 0;
      count.textContent = checked.length > 0 ? String(checked.length) : "";
      selectionText.textContent = checked.length === 0 ? "Nessuna selezione" : `${checked.length} ${checked.length === 1 ? "valore selezionato" : "valori selezionati"}`;
      control.classList.toggle("is-active", checked.length > 0);
      control.querySelectorAll("[data-multi-option]").forEach((row) => row.classList.toggle("is-checked", row.querySelector("[data-multi-checkbox]").checked));
    };

    const allowedOption = (control, row, regions = selectedCodes(regional)) =>
      control !== provincial || !regions.length || regions.includes(row.dataset.regionCode);

    const filterOptions = (control) => {
      const search = control.querySelector("[data-multi-search]");
      const query = search.value.trim().toLocaleLowerCase();
      let visible = 0;
      const regions = selectedCodes(regional);
      control.querySelectorAll("[data-multi-option]").forEach((row) => {
        row.hidden = !allowedOption(control, row, regions) || (query && !row.dataset.optionLabel.includes(query));
        if (!row.hidden) visible += 1;
      });
      control.querySelector("[data-multi-empty]").hidden = visible > 0;
    };

    const syncTerritories = (control) => {
      if (control !== regional && control !== provincial) return;
      let removed = 0;
      if (control === regional && provincial) {
        const regions = selectedCodes(regional);
        provincial.querySelectorAll("[data-multi-checkbox]:checked").forEach((input) => {
          if (!allowedOption(provincial, input.closest("[data-multi-option]"), regions)) {
            input.checked = false;
            removed += 1;
          }
        });
        filterOptions(provincial);
        updateControl(provincial);
      }
      removed += updateMunicipalities();
      const status = document.querySelector("[data-territory-status]");
      if (status) status.textContent = removed
        ? (removed === 1 ? "Rimossa una selezione fuori area." : `Rimosse ${removed} selezioni fuori area.`)
        : "";
    };

    controls.forEach((control) => {
      const menu = control.querySelector("[data-multi-menu]");
      const trigger = control.querySelector("[data-multi-trigger]");
      const search = control.querySelector("[data-multi-search]");
      trigger.addEventListener("click", (event) => {
        event.stopPropagation();
        const willOpen = menu.hidden;
        closeAll(control);
        menu.hidden = !willOpen;
        trigger.setAttribute("aria-expanded", String(willOpen));
        control.classList.toggle("is-open", willOpen);
        if (willOpen) search.focus();
      });
      menu.addEventListener("click", (event) => event.stopPropagation());
      control.addEventListener("change", (event) => {
        if (event.target.matches("[data-multi-checkbox]")) {
          updateControl(control);
          syncTerritories(control);
        }
      });
      if (control.dataset.remoteUrl) {
        updateMunicipalities = installMunicipalitySearch(control, updateControl, menuEvents.signal, scope);
      }
      else {
        control.querySelector("[data-multi-clear]").addEventListener("click", () => {
          control.querySelectorAll("[data-multi-checkbox]").forEach((input) => { input.checked = false; });
          search.value = "";
          filterOptions(control);
          updateControl(control);
          syncTerritories(control);
        });
        control.querySelector("[data-multi-select-all]").addEventListener("click", () => {
          control.querySelectorAll("[data-multi-option]:not([hidden]) [data-multi-checkbox]").forEach((input) => { input.checked = true; });
          updateControl(control);
          syncTerritories(control);
        });
        search.addEventListener("input", () => filterOptions(control));
        filterOptions(control);
      }
      search.addEventListener("keydown", (event) => { if (event.key === "Enter") event.preventDefault(); });
      updateControl(control);
    });
    document.addEventListener("click", () => closeAll(), { signal: menuEvents.signal });
    document.addEventListener("keydown", (event) => { if (event.key === "Escape") closeAll(); }, { signal: menuEvents.signal });
  };
})();
