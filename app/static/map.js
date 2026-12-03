// Tracciati della mappa originale: caricamento per livello e riuso tra ricerche.
(() => {
  const cache = new Map();
  const loadAsset = (url) => {
    if (!cache.has(url)) {
      const pending = fetch(url).then((response) => {
        if (!response.ok) throw new Error("Mappa non disponibile");
        return response.json();
      }).then((data) => {
        if (data.schema_version !== 1 || !Array.isArray(data.items)) throw new Error("Formato della mappa non valido");
        return data.items;
      }).catch((error) => {
        cache.delete(url); // A failed download can be retried.
        throw error;
      });
      cache.set(url, pending);
    }
    return cache.get(url);
  };
  const lightTeal = [185, 228, 222];
  const darkTeal = [0, 94, 101];
  const countColor = (count, maximum) => {
    if (count === 0) return "var(--map-empty)";
    const fraction = maximum === 1 ? 0.55 : (count - 1) / (maximum - 1);
    const channels = lightTeal.map((light, index) => Math.round(light + (darkTeal[index] - light) * fraction));
    return `rgb(${channels.join(", ")})`;
  };

  window.atlanteInitializeMap = ({ areaCounts, selectedLabels, activeFilters, assetUrls }) => {
    window.atlanteMapRequest?.abort();
    let mapRequest = null;
    const svg = document.getElementById("italy-map");
    const mapWrap = document.getElementById("italy-map-wrap");
    const mapLevel = document.getElementById("map-level");
    const legend = document.getElementById("map-legend");
    const legendRange = document.getElementById("map-legend-range");
    const legendMin = document.getElementById("map-legend-min");
    const legendMax = document.getElementById("map-legend-max");
    const legendGradient = document.getElementById("map-legend-gradient");
    const provinceNote = document.getElementById("map-province-note");
    const tooltip = document.getElementById("region-tooltip");
    const status = document.getElementById("map-selection-status");
    const selectionActions = document.getElementById("map-selection-actions");
    const selectionCount = document.getElementById("map-selection-count");
    const areaSummary = document.getElementById("map-area-summary");
    const selectedList = document.getElementById("map-selected-areas");
    const applySelectionButton = document.getElementById("apply-map-selection");
    const clearSelectionButton = document.getElementById("clear-map-selection");
    const filterNames = { regione: "region", provincia: "province" };
    const canonicalKey = (code) => String(code);
    const selectedAreas = {
      region: new Set((activeFilters.regione || []).map(canonicalKey)),
      province: new Set((activeFilters.provincia || []).map(canonicalKey))
    };
    const counts = new Map(Object.entries(areaCounts).map(([level, items]) =>
      [level, new Map(items.map((item) => [canonicalKey(item.code), item]))]));
    const emptyCounts = { count: 0, direct: 0, inherited: 0 };
    const activeCount = Object.values(selectedAreas).reduce((sum, selected) => sum + selected.size, 0);
    const documentLabel = (count) => `${count} ${count === 1 ? "documento" : "documenti"}`;
    const coverageLabel = (direct, inherited) =>
      `${direct} nell’area e nei territori che comprende, ${inherited} da ambiti più ampi`;
    const provinceBreakdown = (direct, inherited) =>
      `Di cui ${direct} ${direct === 1 ? "localizzato" : "localizzati"} e ${inherited} ${inherited === 1 ? "generale" : "generali"} per la regione`;

    const updateLegend = (maximum, level) => {
      legend.hidden = false;
      provinceNote.hidden = level !== "provincia";
      legendRange.hidden = maximum === 0;
      if (!maximum) return;
      legendMin.hidden = maximum === 1;
      legendMax.textContent = documentLabel(maximum);
      const endColor = countColor(maximum, maximum);
      legendGradient.style.background = maximum === 1 ? endColor
        : `linear-gradient(to right, ${countColor(1, maximum)}, ${endColor})`;
    };
    const areaLabel = ({ name, count }) => `${name} · ${documentLabel(count)}`;
    const areaBreakdown = ({ level, direct, inherited }) =>
      level === "provincia" ? provinceBreakdown(direct, inherited) : "";
    const showTooltip = (data, point) => {
      tooltip.textContent = [areaLabel(data), areaBreakdown(data)].filter(Boolean).join("\n");
      tooltip.hidden = false;
      const wrapRect = mapWrap.getBoundingClientRect();
      const tooltipRect = tooltip.getBoundingClientRect();
      let left = point.clientX - wrapRect.left + 12;
      let top = point.clientY - wrapRect.top + 12;
      if (left + tooltipRect.width > wrapRect.width - 8) left -= tooltipRect.width + 24;
      if (top + tooltipRect.height > wrapRect.height - 8) top -= tooltipRect.height + 24;
      tooltip.style.left = `${Math.max(8, left)}px`;
      tooltip.style.top = `${Math.max(8, top)}px`;
    };

    const updateSelectionActions = () => {
      const list = document.createDocumentFragment();
      let size = 0;
      for (const [level, field] of Object.entries(filterNames)) {
        for (const code of selectedAreas[field]) {
          const { label, count, direct, inherited } = counts.get(level)?.get(code) || emptyCounts;
          const name = label || selectedLabels[level]?.[code] || code;
          const row = document.createElement("li");
          const title = document.createElement("strong");
          const total = document.createElement("span");
          title.textContent = `${name} · ${level}`;
          total.textContent = documentLabel(count);
          row.append(title, total);
          if (level === "provincia" || count) {
            const details = document.createElement("small");
            details.textContent = level === "provincia"
              ? provinceBreakdown(direct, inherited) : coverageLabel(direct, inherited);
            row.append(details);
          }
          list.append(row);
          size += 1;
        }
      }
      selectedList.replaceChildren(list);
      areaSummary.hidden = size === 0;
      selectionActions.hidden = size === 0 && activeCount === 0;
      clearSelectionButton.hidden = size === 0;
      selectionCount.textContent = size === 1 ? "1 area selezionata" : `${size} aree selezionate`;
      applySelectionButton.textContent = size ? "Applica aree selezionate" : "Rimuovi filtri della mappa";
    };
    const toggleAreaSelection = (level, code, path) => {
      const selected = selectedAreas[filterNames[level]];
      const key = canonicalKey(code);
      if (selected.has(key)) selected.delete(key);
      else selected.add(key);
      path.classList.toggle("is-selected", selected.has(key));
      path.setAttribute("aria-pressed", String(selected.has(key)));
      path.setAttribute("aria-disabled", String(!selected.has(key) && path.atlanteArea.count === 0));
      updateSelectionActions();
    };
    const applySelectedAreas = () => {
      const params = new URLSearchParams(window.location.search);
      Object.values(filterNames).forEach((key) => params.delete(key));
      Object.entries(selectedAreas).forEach(([level, selected]) => {
        selected.forEach((code) => params.append(level, code));
      });
      params.delete("page");
      try { sessionStorage.setItem("atlante-map-level", mapLevel.value); } catch (error) { /* storage non disponibile */ }
      document.dispatchEvent(new CustomEvent("atlante:navigate", {
        detail: { url: `/?${params.toString()}#elenco-documenti` }
      }));
    };
    const clearSelectedAreas = () => {
      Object.values(selectedAreas).forEach((selected) => selected.clear());
      svg.querySelectorAll(".region-shape.is-selected").forEach((path) => {
        path.classList.remove("is-selected");
        path.setAttribute("aria-pressed", "false");
        path.setAttribute("aria-disabled", String(path.atlanteArea.count === 0));
      });
      updateSelectionActions();
    };

    // Delegate area interactions through the map SVG.
    const pathFor = (event) => event.target.closest?.(".region-shape");
    const pointerTooltip = (event) => {
      const data = pathFor(event)?.atlanteArea;
      if (data) showTooltip(data, event);
    };
    svg.addEventListener("pointerover", pointerTooltip);
    svg.addEventListener("pointermove", pointerTooltip);
    svg.addEventListener("pointerout", () => { tooltip.hidden = true; });
    svg.addEventListener("focusin", (event) => {
      const path = pathFor(event);
      if (!path?.atlanteArea) return;
      const rect = path.getBoundingClientRect();
      showTooltip(path.atlanteArea, {
        clientX: rect.left + rect.width / 2, clientY: rect.top + rect.height / 2
      });
    });
    svg.addEventListener("focusout", () => { tooltip.hidden = true; });
    const selectPath = (event) => {
      if (svg.getAttribute("aria-busy") === "true") return;
      const path = pathFor(event);
      const data = path?.atlanteArea;
      if (data && (data.count > 0 || selectedAreas[filterNames[data.level]].has(canonicalKey(data.code)))) {
        toggleAreaSelection(data.level, data.code, path);
      }
    };
    svg.addEventListener("click", selectPath);
    svg.addEventListener("keydown", (event) => {
      if ((event.key === "Enter" || event.key === " ") && pathFor(event)) {
        event.preventDefault();
        selectPath(event);
      }
    });

    const renderLevel = async (level) => {
      mapRequest?.abort();
      const controller = new AbortController();
      mapRequest = controller;
      window.atlanteMapRequest = controller;
      mapLevel.value = level;
      svg.setAttribute("aria-busy", "true");
      status.textContent = "Caricamento della mappa…";
      updateSelectionActions();
      tooltip.hidden = true;
      // Keep the old shapes visible until their replacement is ready.
      try {
        const items = await loadAsset(assetUrls[level]);
        if (controller.signal.aborted || !svg.isConnected) return;
        const levelCounts = counts.get(level);
        const maxCount = Math.max(0, ...items.map((item) => levelCounts.get(canonicalKey(item.code))?.count || 0));
        const fragment = document.createDocumentFragment();
        for (const item of items) {
          const { label, count, direct, inherited } = levelCounts.get(canonicalKey(item.code)) || emptyCounts;
          const active = selectedAreas[filterNames[level]].has(canonicalKey(item.code));
          const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
          const data = { name: label || item.name, code: item.code, count, direct, inherited, level };
          path.setAttribute("d", item.d);
          path.setAttribute("class", `region-shape${active ? " is-selected" : ""}`);
          path.style.fill = countColor(count, maxCount);
          path.setAttribute("tabindex", count === 0 && !active ? "-1" : "0");
          path.setAttribute("aria-disabled", String(count === 0 && !active));
          path.setAttribute("aria-label", [areaLabel(data), areaBreakdown(data)].filter(Boolean).join(". "));
          if (count > 0 || active) {
            path.setAttribute("role", "button");
            path.setAttribute("aria-pressed", String(active));
            path.classList.add("is-available");
          }
          path.atlanteArea = data;
          const title = document.createElementNS("http://www.w3.org/2000/svg", "title");
          title.textContent = path.getAttribute("aria-label");
          path.appendChild(title);
          fragment.appendChild(path);
        }
        svg.querySelectorAll(".region-shape").forEach((path) => path.remove());
        svg.appendChild(fragment);
        updateLegend(maxCount, level);
        status.textContent = maxCount ? "Seleziona una o più aree e premi “Applica aree selezionate”."
          : "Nessun documento da mostrare sulla mappa.";
      } catch (error) {
        if (controller.signal.aborted || !svg.isConnected) return;
        svg.querySelectorAll(".region-shape").forEach((path) => path.remove());
        legend.hidden = true;
        provinceNote.hidden = true;
        status.textContent = "Mappa non disponibile. Cambia livello per riprovare.";
      } finally {
        if (!controller.signal.aborted && svg.isConnected) svg.removeAttribute("aria-busy");
      }
    };
    applySelectionButton.addEventListener("click", applySelectedAreas);
    clearSelectionButton.addEventListener("click", clearSelectedAreas);
    let initialLevel = "regione";
    try { initialLevel = sessionStorage.getItem("atlante-map-level") || "regione"; } catch (error) { /* storage non disponibile */ }
    mapLevel.addEventListener("change", () => {
      try { sessionStorage.setItem("atlante-map-level", mapLevel.value); } catch (error) { /* storage non disponibile */ }
      renderLevel(mapLevel.value);
    });
    renderLevel(Object.hasOwn(filterNames, initialLevel) ? initialLevel : "regione");
  };
})();
