(() => {
  const form = document.querySelector("[data-import-review]");
  if (!form) return;
  const decision = document.querySelector("[data-editorial-decision]");
  const toolbar = form.querySelector("[data-import-toolbar]");
  const reserveToolbarSpace = () => {
    document.documentElement.style.scrollPaddingBlockEnd = `${toolbar.offsetHeight}px`;
  };
  reserveToolbarSpace();
  if (window.ResizeObserver) new ResizeObserver(reserveToolbarSpace).observe(toolbar);
  const confirm = form.querySelector("[data-import-confirm]");
  const recheck = form.querySelector("[data-import-recheck]");
  const status = form.querySelector("[data-import-status]");
  const statusTitle = form.querySelector("[data-import-status-title]");
  const help = form.querySelector("[data-import-help]");
  const filters = form.querySelector("[data-local-filters]");
  const rows = Array.from(form.querySelectorAll("[data-review-row]"));
  const choicesByRow = new Map(rows.map(row => [row,
    Array.from(row.querySelectorAll("[data-choice-fields]"), input => ({
      input, fields: JSON.parse(input.dataset.choiceFields),
    })),
  ]));
  const fieldTemplate = form.querySelector("[data-import-editor-field]");
  const enhanceField = window.atlanteEditFields(form);
  const openListPanels = (row) => {
    for (const panel of row.querySelectorAll("[data-list-key]")) {
      const input = document.getElementById("value-" + panel.dataset.listKey);
      enhanceField(input);
    }
    for (const panel of row.querySelectorAll("[data-parent-review]")) {
      if (panel.hasAttribute("data-initialized")) continue;
      const model = JSON.parse(panel.dataset.parentReview);
      const fieldInput = (field) => document.getElementById("value-" + row.id.slice("import-row-".length) + ":" + field);
      for (const name of [model.field, ...model.columns.map(c => c.field)]) enhanceField(fieldInput(name));
      window.atlanteParentReview(panel, row, model, fieldInput);
      panel.setAttribute("data-initialized", "");
    }
  };
  // Attach each field to its single editor even if the general form opens first.
  for (const panel of form.querySelectorAll("[data-list-key]")) {
    panel.id = "list-value-" + panel.dataset.listKey;
  }
  const populateEditor = (editor) => {
    const order = JSON.parse(editor.dataset.fieldOrder);
    for (const fields of editor.querySelectorAll("[data-import-extra]")) {
      for (const [key, label, value] of JSON.parse(fields.dataset.importExtra)) {
        const field = fieldTemplate.content.cloneNode(true);
        const marker = field.querySelector("input");
        const textarea = field.querySelector("textarea");
        const textLabel = field.querySelector("label[for]");
        marker.id = `edit-${key}`;
        marker.value = key;
        textarea.id = `value-${key}`;
        textarea.name = `valore:${key}`;
        textarea.dataset.manualCheck = marker.id;
        textarea.defaultValue = value;
        textLabel.htmlFor = textarea.id;
        textLabel.textContent = label;
        fields.append(field);
      }
      const ordered = [...fields.children].sort((a, b) =>
        order.indexOf(a.querySelector("textarea").id.slice(6)) - order.indexOf(b.querySelector("textarea").id.slice(6)));
      fields.append(...ordered);
      fields.removeAttribute("data-import-extra");
      for (const input of fields.querySelectorAll("textarea[data-manual-check]")) enhanceField(input);
    }
  };
  form.addEventListener("toggle", (event) => {
    if (event.target.matches("[data-review-row][open]")) openListPanels(event.target);
    if (event.target.matches("[data-import-editors][open]")) populateEditor(event.target);
  }, true);
  for (const editor of form.querySelectorAll("[data-import-editors]")) {
    editor.hidden = false;
    if (editor.open) populateEditor(editor);
  }
  for (const button of form.querySelectorAll("[data-import-correct]")) button.hidden = false;
  form.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-import-correct]");
    if (button) {
      const row = button.closest("[data-review-row]");
      const editor = row.querySelector("[data-import-editors]");
      editor.open = true;
      populateEditor(editor);
      const input = document.getElementById(`value-${button.dataset.importCorrect}`);
      const control = await enhanceField(input);
      if (control instanceof HTMLDetailsElement) {
        control.open = true;
        control.querySelector('input[type="search"]').focus({preventScroll: true});
      } else {
        control.focus({preventScroll: true});
      }
      if (button.dataset.areaPosition && control === input) {
        const items = Array.from(input.value.matchAll(/[^;,|]+/g)).filter(([value]) => value.trim());
        const item = items[Number(button.dataset.areaPosition) - 1];
        if (item?.[0].trim() === button.dataset.areaValue) {
          const start = item.index + item[0].length - item[0].trimStart().length;
          input.setSelectionRange(start, start + button.dataset.areaValue.length);
        }
      }
      control.scrollIntoView({block: "center"});
    }
    const link = event.target.closest("[data-import-duplicate-link]");
    if (link) {
      const group = document.getElementById(link.hash.slice(1));
      event.preventDefault();
      group.open = true;
      const summary = group.querySelector("summary");
      summary.focus({preventScroll: true});
      summary.scrollIntoView({block: "start"});
    }
  });
  form.addEventListener("formdata", ({formData}) => {
    if (decision) {
      formData.set("bozza_posizione", decision.elements.posizione.value);
      formData.set("bozza_motivo", decision.elements.nota.value);
    }
    const selected = new Set(formData.getAll("manuale"));
    for (const name of Array.from(formData.keys())) {
      if (name.startsWith("valore:") && !selected.has(name.slice(7))) formData.delete(name);
    }
  });
  const draftKey = form.dataset.importReview;
  const disclosureKey = `atlante-review-open:${draftKey}`;
  const disclosures = Array.from(form.querySelectorAll(
    "[data-review-context], [data-import-editors]"
  ));
  let returnTo = null;
  let lastChanged = null;
  try {
    const saved = JSON.parse(sessionStorage.getItem(disclosureKey) || "{}");
    const opened = new Set(saved.open || []);
    for (const details of disclosures) {
      if (opened.has(details.id)) details.open = true;
    }
    returnTo = document.getElementById(saved.target) || document.getElementById(saved.fallback);
    if (returnTo) returnTo.open = true;
    sessionStorage.setItem(disclosureKey, JSON.stringify({open: saved.open}));
  } catch (error) { /* storage non disponibile */ }
  if (form.dataset.jumpLine) {
    returnTo = document.getElementById("import-row-" + form.dataset.jumpLine);
    if (returnTo) returnTo.open = true;
  }
  for (const row of rows) if (row.open) openListPanels(row);

  form.addEventListener("submit", (event) => {
    if (window.atlanteRequestPickerDecision(form.querySelector("[data-pending-selection]"))) {
      event.preventDefault();
      return;
    }
    const {submitter} = event;
    const target = submitter === confirm ? null : submitter?.closest("[data-review-context]") || lastChanged;
    if (filters && target?.matches("[data-review-row]")) {
      form.elements.riga_aperta.value = target.id.slice("import-row-".length);
    }
    try {
      sessionStorage.setItem(disclosureKey, JSON.stringify({
        open: disclosures.filter((details) => details.open).map((details) => details.id),
        target: target?.id,
        fallback: target?.dataset.firstRow,
      }));
    } catch (error) { /* storage non disponibile */ }
  });

  if (filters) {
    const selected = form.elements.segnalate;
    const empty = form.querySelector("[data-review-empty]");
    const returnNote = form.querySelector("[data-review-return-note]");
    const groups = [...form.querySelectorAll(".import-file-duplicate")];
    const groupPanel = form.querySelector(".import-file-duplicates");
    let pinned = returnTo?.matches("[data-review-row]") ? returnTo : document.getElementById("import-row-" + form.elements.riga_aperta.value);
    const showRows = () => {
      const onlyPending = selected.value === "1";
      for (const link of filters.querySelectorAll("[data-view]")) {
        if (link.dataset.view === selected.value) link.setAttribute("aria-current", "true");
        else link.removeAttribute("aria-current");
      }
      for (const row of rows) row.hidden = onlyPending && row !== pinned && !row.hasAttribute("data-attention");
      const activeGroups = new Set(rows.filter(row => !row.hidden).flatMap(row =>
        [...row.querySelectorAll("[data-import-duplicate-link]")].map(link => link.hash.slice(1))));
      for (const group of groups) group.hidden = !activeGroups.has(group.id);
      if (groupPanel) groupPanel.hidden = groups.every(group => group.hidden);
      returnNote.hidden = !(onlyPending && pinned && !pinned.hasAttribute("data-attention"));
      empty.hidden = rows.some(row => !row.hidden);
    };
    filters.addEventListener("click", event => {
      const link = event.target.closest("[data-view]");
      if (!link || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      selected.value = link.dataset.view;
      form.elements.riga_aperta.value = "0";
      pinned = null;
      history.replaceState(history.state, "", link.href);
      showRows();
    });
    showRows();
  }
  if (returnTo) requestAnimationFrame(() => {
    const summary = returnTo.querySelector(":scope > summary");
    (summary || returnTo).focus({preventScroll: true});
    returnTo.scrollIntoView({block: "start"});
  });

  const cases = Array.from(form.querySelectorAll("[data-import-case]"));
  const fileChoices = Array.from(form.querySelectorAll("[data-file-duplicate-choice]"));
  const initialToolbar = {
    retry: recheck?.classList.contains("button-primary"), disabled: confirm.disabled, state: status.dataset.state,
    title: statusTitle.textContent, help: help.innerHTML,
  };
  const editedControls = new Set();
  const markEdited = (control, edited) => {
    if (edited) editedControls.add(control);
    else editedControls.delete(control);
  };
  const catalogueChoice = (section) => {
    const target = section.querySelector("[data-import-target]").value;
    if (!target) return "";
    const reason = section.querySelector('input[name^="motivo:"]').value.trim();
    const fields = [...section.querySelectorAll("[data-import-choose]")]
      .filter(label => label.dataset.importChoose === target)
      .map(label => label.querySelector("select").value);
    return JSON.stringify([target, reason, fields]);
  };
  const verifiedCases = new Map(cases.map(section => [section, {
    choice: catalogueChoice(section), state: section.dataset.caseState,
  }]));
  const verifiedFileChoices = new Map(fileChoices.map(choice => {
    const badge = choice.closest("[data-review-context]").querySelector("[data-file-duplicate-status]");
    return [choice, {badge, value: choice.value, text: badge.textContent, className: badge.className}];
  }));
  const updateCandidates = () => {
    let missing = 0;
    for (const section of cases) {
      const selected = section.querySelector("[data-import-target]").value;
      let missingFields = 0;
      for (const label of section.querySelectorAll("[data-import-choose]")) {
        label.hidden = label.dataset.importChoose !== selected;
        if (!label.hidden && !label.querySelector("select").value) missingFields += 1;
      }
      const guidance = section.querySelector("[data-case-help]");
      if (!selected) guidance.textContent = "Scegli se integrare il documento o aggiungerlo come distinto.";
      else if (missingFields) {
        guidance.textContent = missingFields === 1
          ? "Scegli ancora un valore da conservare."
          : `Scegli ancora ${missingFields} valori da conservare.`;
      } else {
        guidance.textContent = section.dataset.caseState === "decisione_pronta"
          ? "" : "Premi Salva e verifica per controllare la decisione.";
      }
      if (!selected || missingFields) missing += 1;
    }
    return missing + fileChoices.filter((choice) => !choice.value && !choice.hasAttribute("data-optional")).length;
  };
  function updateProposalChoices(row) {
    const choices = choicesByRow.get(row);
    const editedFields = new Set([...row.querySelectorAll("textarea[data-manual-check]")]
      .filter(input => input.value !== input.defaultValue)
      .map(input => input.id.split(":").at(-1)));
    const areaEdited = ["area_regione", "area_provincia", "area_comune"].some(field => editedFields.has(field));
    const manualConflicts = new Set();
    const chosenFields = new Set();
    for (const {input, fields} of choices) {
      if (fields.some(field => editedFields.has(field)) || (input.name === "territorio" && areaEdited)) {
        manualConflicts.add(input);
      }
      if (manualConflicts.has(input) || !input.isConnected) input.checked = false;
      if (input.checked) fields.forEach(field => chosenFields.add(field));
      markEdited(input, input.checked);
    }
    for (const {input, fields} of choices) {
      if (!input.isConnected) continue;
      const manual = manualConflicts.has(input);
      input.disabled = manual || (!input.checked && fields.some(field => chosenFields.has(field)));
      const notice = input.closest("label").nextElementSibling;
      notice.hidden = !input.disabled;
      if (input.disabled) notice.textContent = manual
        ? "Salva e verifica i campi modificati per aggiornare questa proposta."
        : "Annulla la scelta in bozza per selezionare questa alternativa.";
    }
  }
  const verifiedRowBadges = new Map(rows.map(row => {
    const badge = row.querySelector("summary .import-row-status .import-badge");
    return [row, {badge, label: badge.textContent, className: badge.className}];
  }));

  function updateRowCorrections(row) {
    const states = [];
    const selected = choicesByRow.get(row).filter(({input}) => input.isConnected && input.checked && !input.disabled);
    for (const panel of row.querySelectorAll("[data-list-key], [data-parent-review]")) {
      if (panel.dataset.listKey) {
        document.getElementById("value-" + panel.dataset.listKey)?.listReview?.updateStatus();
      }
      states.push(panel.dataset.correctionState || "error");
    }
    for (const issue of row.querySelectorAll("[data-issue-editor]")) {
      if (issue.closest("[data-list-fallback][hidden]")) continue;
      const key = issue.dataset.issueEditor;
      const input = key && document.getElementById("value-" + key);
      const covered = (input && input.value !== input.defaultValue) ||
        selected.some(choice => issue.contains(choice.input) || (key && choice.fields.includes(key.split(":").at(-1))));
      const state = covered ? "draft" : issue.hasAttribute("data-delegated") ? "delegated" : "error";
      states.push(state);
      setFieldHeading(issue.querySelector(".import-field-heading"), state);
    }
    for (const proposal of row.querySelectorAll("[data-row-proposal]")) {
      states.push(selected.some(choice => proposal.contains(choice.input)) ? "draft" : "error");
    }
    const pending = states.includes("draft") && !states.includes("error") && !row.hasAttribute("data-awaits-duplicate");
    const {badge, label, className} = verifiedRowBadges.get(row);
    badge.textContent = pending ? draftCorrectionLabel : label;
    badge.className = pending ? "import-badge review" : className;
    const block = row.querySelector("[data-submission-block]");
    if (block) block.hidden = pending;
  }
  const changed = (event) => {
    const choice = event.target.hasAttribute("data-choice-fields");
    if (!choice && event.target.closest("[data-editor-control], [data-list-panel]")) return;
    lastChanged = event.target.closest("[data-review-context]");
    if (event.target.name === "nota") markEdited(event.target, event.target.value !== event.target.defaultValue);
    const marker = event.target.dataset.manualCheck;
    if (marker) {
      const edited = event.target.value !== event.target.defaultValue;
      document.getElementById(marker).disabled = !event.target.hasAttribute("data-reviewed") && !edited;
      markEdited(event.target, edited);
    }
    const row = event.target.closest("[data-review-row]");
    if (row && (marker || choice)) {
      updateProposalChoices(row);
      updateRowCorrections(row);
    }
    const currentCase = event.target.closest("[data-import-case]");
    if (currentCase) {
      const verified = verifiedCases.get(currentCase);
      const edited = catalogueChoice(currentCase) !== verified.choice;
      currentCase.dataset.caseState = edited ? "da_decidere" : verified.state;
      markEdited(currentCase, edited);
    }
    const fileChoice = verifiedFileChoices.get(event.target);
    if (fileChoice) {
      const edited = event.target.value !== fileChoice.value;
      const label = event.target.value ? "Da verificare" : "Da decidere";
      fileChoice.badge.textContent = edited ? label : fileChoice.text;
      fileChoice.badge.className = edited ? "import-badge review" : fileChoice.className;
      markEdited(event.target, edited);
    }
    const missing = updateCandidates();
    const edited = editedControls.size > 0;
    const dataEdited = [...editedControls].some(control => control.name !== "nota");
    confirm.disabled = initialToolbar.disabled || dataEdited;
    for (const note of form.querySelectorAll("[data-delegated-note]:not([hidden])")) {
      updateDelegatedNote(note, !confirm.disabled);
    }
    status.dataset.state = edited ? "waiting" : initialToolbar.state;
    statusTitle.textContent = edited ? "Modifiche non salvate" : initialToolbar.title;
    if (edited) {
      help.textContent = missing
        ? "Completa le scelte sui doppioni. Poi premi Salva e verifica per aggiornare l’anteprima."
        : "Premi Salva e verifica per salvare le modifiche e aggiornare l’anteprima.";
    } else help.innerHTML = initialToolbar.help;
    recheck?.classList.toggle("button-primary", edited || initialToolbar.retry);
    recheck?.classList.toggle("button-secondary", !(edited || initialToolbar.retry));
  };
  form.addEventListener("change", changed);
  form.addEventListener("input", changed);
  updateCandidates();

  const exit = document.querySelector("[data-review-exit]");
  const error = exit.querySelector("[data-save-error]");
  let continuation;
  exit.addEventListener("cancel", event => {
    if (exit.querySelector("[data-save-continue]").disabled) event.preventDefault();
  });
  let leaving = false;
  const reviewDirty = () => editedControls.size > 0 || !!form.querySelector("[data-pending-selection]");
  const decisionDirty = () => decision && [decision.elements.posizione, decision.elements.nota]
    .some(input => input.value !== input.defaultValue);
  const dirty = () => form.isConnected && (reviewDirty() || decisionDirty());
  decision?.addEventListener("input", () => {
    const changed = decisionDirty();
    if (changed) statusTitle.textContent = "Modifiche non salvate";
    else if (!reviewDirty()) statusTitle.textContent = initialToolbar.title;
  });
  const ask = (next) => {
    continuation = next;
    error.hidden = true;
    exit.showModal();
    exit.querySelector("[data-stay]").focus();
  };
  exit.querySelector("[data-stay]").onclick = () => exit.close();
  exit.querySelector("[data-discard]").onclick = () => {
    exit.close();
    leaving = true;
    continuation();
  };
  exit.querySelector("[data-save-continue]").onclick = async () => {
    if (form.querySelector("[data-pending-selection]")) {
      exit.close();
      window.atlanteRequestPickerDecision(form.querySelector("[data-pending-selection]"));
      return;
    }
    const buttons = [...exit.querySelectorAll("button")];
    buttons.forEach(button => button.disabled = true);
    try {
      const response = await fetch(form.action, {
        method: "POST", body: new URLSearchParams(new FormData(form)),
        headers: {"X-Review-Save": "1"}
      });
      if (response.status === 409 && response.headers.get("X-Review-Conflict")) {
        const page = new DOMParser().parseFromString(await response.text(), "text/html");
        const main = page.querySelector("main");
        if (main) {
          leaving = true;
          exit.close();
          document.querySelector("main").replaceWith(main);
          main.querySelector("h1")?.scrollIntoView();
          return;
        }
      }
      if (!response.ok || !response.headers.get("content-type")?.includes("application/json")) {
        throw new Error(response.status === 409 ? "La bozza è cambiata in un’altra scheda. I campi digitati sono ancora qui." : "Salvataggio non riuscito. Controlla la sessione e riprova.");
      }
      const saved = await response.json();
      for (const field of document.querySelectorAll('input[name="revisione"]')) field.value = saved.revision;
      editedControls.clear();
      leaving = true;
      exit.close();
      if (saved.changed) location.reload();
      else continuation();
    } catch (failure) {
      error.textContent = failure.message;
      error.hidden = false;
    } finally {
      buttons.forEach(button => button.disabled = false);
    }
  };
  document.addEventListener("click", event => {
    const link = event.target.closest("a[href]");
    if (!link || link.target === "_blank" || link.hasAttribute("download") || link.getAttribute("href").startsWith("#") ||
        event.defaultPrevented || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || !dirty()) return;
    event.preventDefault();
    ask(() => location.assign(link.href));
  });
  document.addEventListener("submit", event => {
    if (event.defaultPrevented) return;
    if (!form.isConnected) return;
    if (event.target === decision && event.submitter?.value === "decision_draft") {
      event.preventDefault();
      form.requestSubmit(recheck);
      return;
    }
    if (event.target === form && event.submitter === confirm && decision &&
        (decision.elements.nota.value.trim() || decision.elements.posizione.value.trim()) &&
        !window.confirm("Pubblicare e chiudere la bozza della decisione? La motivazione privata non accompagnerà la pubblicazione.")) {
      event.preventDefault();
      return;
    }
    if (event.target === form || leaving || !dirty() || (event.target === decision && !reviewDirty())) {
      leaving = true;
      return;
    }
    event.preventDefault();
    const other = event.target, button = event.submitter;
    ask(() => other.requestSubmit(button));
  });
  window.addEventListener("beforeunload", event => {
    if (!leaving && dirty()) { event.preventDefault(); event.returnValue = ""; }
  });
  window.addEventListener("pageshow", () => { leaving = false; });
})();
