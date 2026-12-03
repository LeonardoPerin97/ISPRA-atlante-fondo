// Keep the workbook column in the heading when a draft correction changes its status.
const draftCorrectionLabel = "Correzione da salvare";
const delegatedParameterLabel = "Parametro da verificare dall’amministratore";

function setFieldHeading(heading, state) {
  if (!heading || heading.dataset.fieldState === state) return;
  const prefix = heading.querySelector("span");
  if (state === "warning" || state === "delegated") {
    const badge = document.createElement("strong");
    badge.className = "import-warning-label";
    badge.textContent = state === "warning" ? "Avviso" : delegatedParameterLabel;
    prefix.replaceChildren(badge, state === "warning" ? " campo" : " ·");
  } else {
    const error = heading.querySelectorAll("code").length === 1 ? "errore nel campo" : "errore nei campi";
    prefix.textContent = state === "draft" ? draftCorrectionLabel + " ·" : error;
  }
  heading.classList.toggle("is-warning", state === "warning" || state === "delegated");
  heading.classList.toggle("is-pending", state === "draft");
  heading.dataset.fieldState = state;
}

function updateDelegatedNote(note, canSend) {
  note.textContent = canSend ? "Puoi inviare il contributo." : "L’amministratore verificherà questo parametro dopo l’invio.";
}

window.atlanteRequestPickerDecision = (picker) => {
  if (!picker?.hasAttribute("data-pending-selection")) return false;
  for (let node = picker.parentElement; node && !(node instanceof HTMLFormElement); node = node.parentElement) {
    if (node instanceof HTMLDetailsElement) node.open = true;
    if (node.hasAttribute("data-review-row")) node.hidden = false;
  }
  picker.querySelector("[role=status]").textContent = "Applica la selezione oppure premi Chiudi per scartarla.";
  picker.querySelector(".list-actions button").focus();
  return true;
};

/* A cell keeps its Excel order. Each correction replaces exactly one occurrence. */
window.atlanteListReview = ({input, panel, group, field, fold, make, bind, setValue, choices, vocabularyUrl, relatedList}) => {
  const nouns = {area_regione: "regione", area_provincia: "provincia", area_comune: "comune", parametri: "parametro"};
  const noun = nouns[group];
  const female = ["regione", "provincia"].includes(noun);
  const parameter = group === "parametri";
  const article = female ? "una " : "un ";
  const namesList = new Intl.ListFormat("it");
  const editor = input.closest("[data-import-editors]");
  const original = input.value;
  const button = (text, action, secondary = false) => {
    const node = make("button", secondary ? "list-text-action" : "button button-secondary", text);
    node.type = "button";
    node.addEventListener("click", action);
    return node;
  };
  const models = JSON.parse(panel ? panel.dataset.listModel : editor.dataset.listModels);
  const model = panel ? models : models[field];
  const title = model?.title || (parameter ? "Parametri della matrice " + field.split("_").at(-1) : input.previousElementSibling.textContent);
  // Fields skipped by file-level checks may have a raw input but no validated model yet.
  const initial = model?.items || (original && original !== "[SVUOTA]"
    ? original.split(/[;,|]/).map((word) => ({raw: word.trim(), problem: "Voce da verificare."})) : []);
  const slots = initial.map((item) => ({...item, replacement: null}));
  const proposedAdditions = new Map();
  const control = make("section", "import-list-panel list-in-editor");
  const roots = panel ? [panel, control] : [control];
  const heading = panel?.querySelector(".import-field-heading");
  const delegatedNote = panel?.querySelector("[data-delegated-note]");
  const branches = new Map(Array.from(panel?.querySelectorAll("[data-branch-slot]") || [],
    (node) => [Number(node.dataset.branchSlot), node]));
  const views = roots.map((root) => {
    root.tabIndex = -1;
    root.setAttribute("aria-label", title);
    const count = make("p", "list-count");
    count.setAttribute("role", "status");
    const recognized = make("div", "list-recognized");
    const problems = make("div", "list-problems");
    const tools = make("div", "list-actions");
    root.append(count, recognized, problems, tools);
    return {root, count, recognized, problems, tools, editable: root === control};
  });
  const picker = make("div", "list-picker");
  picker.hidden = true;
  control.append(picker);
  let opening = 0;
  let returnButton;

  const labelFor = (value, label) => {
    if (!parameter || label === value || label.toUpperCase().includes("(" + value + ")")) return label;
    return label + " (" + value + ")";
  };
  const order = (slot) => slot.replacement === null ? [slot.raw] : slot.replacement.map(([value]) => value);
  const changed = () => slots.some((slot) => slot.replacement !== null);
  function closePicker(focus = true) {
    opening++;
    picker.hidden = true;
    picker.removeAttribute("data-pending-selection");
    picker.replaceChildren();
    if (focus && returnButton?.isConnected) returnButton.focus();
  }
  for (const root of roots) root.addEventListener("click", (event) => {
    if (picker.contains(event.target) || !event.target.closest("button, .proposal-choice")
        || !window.atlanteRequestPickerDecision(picker)) return;
    // An action in this same cell would rebuild the open picker and discard its choices.
    event.preventDefault();
    event.stopPropagation();
  }, true);
  function sync() {
    closePicker(false);
    render();
    if (changed()) {
      setValue(input, slots.flatMap(order).join(" | "));
    } else {
      input.value = original;
      input.dispatchEvent(new Event("input", {bubbles: true}));

    }
  }
  function replace(slot, selection) {
    const origin = panel?.contains(document.activeElement) ? panel : control;
    if (slot.provinceLinks?.length) {
      const retained = new Set((selection || []).map(([value]) => fold(value)));
      const remaining = slot.provinceLinks.filter(({towns}) => towns.some((town) => retained.has(town)));
      if (remaining.length < slot.provinceLinks.length) {
        if (relatedList("area_provincia").requestPickerDecision()) return;
        for (const link of slot.provinceLinks) if (!remaining.includes(link)) link.release();
        slot.provinceLinks = remaining;
      }
    }
    if (slot.added && selection?.length === 0) slots.splice(slots.indexOf(slot), 1);
    else slot.replacement = selection;
    sync();
    origin.focus({preventScroll: true});
  }

  function applyTerritorySplit(slot, draft) {
    const provinces = relatedList("area_provincia");
    if (provinces.requestPickerDecision()) return;
    slot.provinceLinks = draft.province.map(({valore, comuni}) => ({
      towns: comuni.map(fold), release: provinces.revise([valore], []),
    }));
    replace(slot, draft.comuni.map((value) => [value, value]));
  }
  for (const [index, branch] of branches) {
    for (const choice of branch.querySelectorAll("[data-territory-split]")) {
      const label = choice.closest("label");
      const draft = JSON.parse(choice.dataset.territorySplit);
      const apply = button(label.querySelector(".proposal-apply").textContent,
        () => applyTerritorySplit(slots[index], draft));
      label.replaceWith(apply);
    }
  }

  async function openPicker(slot, trigger, anchor, position = null) {
    closePicker(false);
    const turn = opening;
    returnButton = trigger;
    anchor.after(picker);
    picker.hidden = false;
    const label = make("label", "", parameter ? "Cerca per nome, codice o sinonimo" : "Cerca " + article + noun + " per nome o codice");
    const search = make("input");
    search.type = "search";
    search.autocomplete = "off";
    label.append(search);
    const selected = new Map();
    const selectedNodes = make("div", "list-selected");
    const results = make("div", "list-results");
    const info = make("p", "import-help", "Caricamento delle voci…");
    info.setAttribute("role", "status");
    const actions = make("div", "list-actions");
    const apply = button(slot ? "Sostituisci la voce" : "Aggiungi all’elenco", () => {
      if (!selected.size) return;
      const picks = [...selected].map(([value, choice]) => [value, choice.label]);
      if (slot) {
        const values = position === null ? picks : effective(slot).flatMap((entry, i) => i === position ? picks : [entry]);
        replace(slot, values);
      }
      else {
        for (const pick of picks) slots.push({added: true, raw: "", replacement: [pick]});
        sync();
        trigger.focus();
      }
    });
    apply.disabled = true;
    actions.append(apply, button("Chiudi", () => closePicker(), true));
    picker.append(label, selectedNodes, info, results, actions);
    search.focus();
    // Enter in the search field must never submit the workbook form.
    search.addEventListener("keydown", (event) => {
      if (event.key === "Enter") { event.preventDefault(); results.querySelector("button")?.focus(); }
    });
    picker.onkeydown = (event) => {
      if (event.key === "Escape") { event.preventDefault(); closePicker(); }
    };
    let options;
    try { options = await choices(); }
    catch {
      if (turn === opening) info.textContent = "Ricerca temporaneamente indisponibile. Chiudi e riapri per riprovare.";
      return;
    }
    if (turn !== opening) return;
    function showMatches() {
      const terms = fold(search.value).split(" ").filter(Boolean);
      const query = fold(search.value);
      const matches = terms.length ? options.filter((choice) => !selected.has(choice.value)
        && terms.every((term) => choice.search.includes(term))) : [];
      const rank = (choice) => choice.exact.has(query) ? 0 : choice.search.startsWith(query) ? 1 : 2;
      matches.sort((a, b) => rank(a) - rank(b));
      info.textContent = !terms.length ? "Scrivi per cercare." : !matches.length ? "Nessuna corrispondenza."
        : matches.length > 12 ? "Prime 12 corrispondenze. Affina la ricerca per vedere le altre." : "";
      results.replaceChildren(...matches.slice(0, 12).map((choice) => {
        const pick = button(labelFor(choice.value, choice.label), () => {
          selected.set(choice.value, choice);
          showMatches();
          search.select();
          search.focus();
        }, true);
        return pick;
      }));
      selectedNodes.replaceChildren(...[...selected.values()].map((choice) => {
        const remove = button(labelFor(choice.value, choice.label) + " ×", () => {
          selected.delete(choice.value); showMatches(); search.focus();
        }, true);
        remove.setAttribute("aria-label", "Togli dalla selezione " + choice.label);
        return remove;
      }));
      apply.disabled = !selected.size;
      picker.toggleAttribute("data-pending-selection", selected.size > 0);
      if (selected.size) info.textContent = selected.size + (selected.size === 1
        ? " voce selezionata." : " voci selezionate.") + " " + (info.textContent || "");
    }
    search.addEventListener("input", showMatches);
    showMatches();
  }

  function vocabLink(query) {
    const link = make("a", "list-vocabulary", "Apri Vocabolari");
    const url = new URL(vocabularyUrl, document.baseURI);
    if (query) url.searchParams.set("q", query.slice(0, 200));
    link.href = url.href;
    link.target = "_blank";
    link.rel = "noopener";
    return link;
  }

  const effective = (slot) => slot.replacement ?? [[slot.value || slot.raw, slot.label || slot.raw]];

  function itemCard(slot, index, editable) {
    const card = make("div", "list-item");
    const values = make("div", "list-value-comparison");
    const originalBox = make("div");
    originalBox.append(make("small", "list-caption", (slot.draft ? "Valore in bozza" : "Valore nel file") + " · Voce " + (index + 1)),
      make("strong", "list-original", slot.raw || "Voce vuota"));
    values.append(originalBox);
    card.append(values);
    const actions = make("div", "list-actions");
    if (slot.replacement !== null) {
      card.classList.add("is-resolved");
      const outcome = make("div", "list-proposal");
      outcome.append(make("small", "list-caption", "Scelta in bozza"), make("strong", "",
        slot.replacement.map(([v, l]) => labelFor(v, l)).join(" · ") || "Voce rimossa"));
      values.append(outcome);
      actions.append(button("Annulla", () => replace(slot, null), true));
    } else {
      if (slot.warning || slot.delegated) card.classList.add("is-warning");
      const options = slot.options || [];
      if (options.length && (!editable || !panel)) {
        const suggested = make("div", "list-proposal");
        suggested.append(make("small", "list-caption", options.length > 1 ? "Proposte" : "Proposta"));
        for (const option of options) {
          const names = option.map(([v, l]) => labelFor(v, l));
          const text = option.length > 1 ? "Separa in " + namesList.format(names) : "Sostituisci con " + names[0];
          suggested.append(button(text, () => replace(slot, option)));
        }
        values.append(suggested);
      }
      const message = slot.delegated ? "Il valore letto non compare nel vocabolario dei parametri." : slot.problem || slot.warning;
      card.append(make("p", "import-help", message));
      if (!editable && branches.has(index)) card.append(branches.get(index));
      const manual = button("Cerca " + (options.length && (!editable || !panel) ? (female ? "un’altra " : "un altro ") : article) + noun,
        () => openPicker(slot, manual, actions), true);
      actions.append(manual, button("Rimuovi questa voce", () => replace(slot, []), true));
      if (parameter && !editable && slot.problem) actions.append(vocabLink(slot.raw));
    }
    card.append(actions);
    return card;
  }

  function render() {
    control.append(picker);
    for (const {recognized, problems, editable} of views) {
      recognized.replaceChildren();
      problems.replaceChildren();
      for (const [index, slot] of slots.entries()) {
        if ((slot.problem || slot.warning) && slot.replacement === null) {
          problems.append(itemCard(slot, index, editable));
          continue;
        }
        if (!editable && slot.replacement !== null && (slot.problem || slot.warning)) {
          problems.append(itemCard(slot, index, false));
        }
        for (const [position, [value, label]] of effective(slot).entries()) {
          const chip = make("span", "list-chip");
          if (editable) {
            const edit = button(labelFor(value, label), () => openPicker(slot, edit, recognized, position), true);
            edit.setAttribute("aria-label", "Modifica " + label);
            const remove = button("×", () => {
              replace(slot, effective(slot).filter((entry, i) => i !== position));
            }, true);
            remove.setAttribute("aria-label", "Rimuovi " + label);
            chip.append(edit, remove);
          } else chip.textContent = labelFor(value, label);
          recognized.append(chip);
        }
        if (editable && slot.replacement !== null && !slot.added) {
          const line = make("div", "list-actions");
          const original = slot.raw || "voce vuota";
          const undo = button("Annulla", () => replace(slot, null), true);
          undo.setAttribute("aria-label", "Annulla modifica a " + original);
          line.append(make("small", "list-caption", "Valore nel file · " + original), undo);
          problems.append(line);
        }
      }
    }
    updateStatus();
  }

  // A branch proposal is a checkbox. Simple replacements already live in the slot.
  function updateStatus() {
    let unresolved = 0, delegated = 0, warnings = 0, recognized = 0, staged = false;
    for (const [index, slot] of slots.entries()) {
      if (slot.replacement !== null) {
        recognized += slot.replacement.length;
        if (slot.problem || slot.warning) staged = true;
      } else if (branches.get(index)?.querySelector("input[data-choice-fields]:checked")) {
        staged = true;
      } else if (slot.delegated) delegated++;
      else if (slot.problem) unresolved++;
      else if (slot.warning) warnings++;
      else recognized++;
    }
    const participle = female ? (recognized === 1 ? "riconosciuta" : "riconosciute")
      : (recognized === 1 ? "riconosciuto" : "riconosciuti");
    for (const {count} of views) {
      count.textContent = recognized + " " + participle
        + (unresolved || !delegated ? " · " + unresolved + " da correggere" : "")
        + (delegated ? " · " + delegated + " per l’amministratore" : "")
        + (warnings ? " · " + warnings + (warnings === 1 ? " avviso" : " avvisi") : "")
        + (changed() || staged ? " · " + draftCorrectionLabel : "");
      count.classList.toggle("has-errors", unresolved > 0);
      count.classList.toggle("has-delegated", delegated > 0);
    }
    if (!panel) return;
    const state = unresolved ? "error" : delegated ? "delegated" : staged ? "draft" : "warning";
    setFieldHeading(heading, state);
    panel.dataset.correctionState = state;
    if (delegatedNote) {
      delegatedNote.hidden = !delegated;
      updateDelegatedNote(delegatedNote, !input.form.querySelector("[data-import-confirm]").disabled);
    }
  }

  input.listReview = {
    updateStatus,
    at: (index) => slots[index] ? effective(slots[index]).map(([v]) => v) : [],
    values: () => slots.flatMap((s) => effective(s).map(([v]) => v)),
    canonical: (value) => slots.find(s => !s.added && fold(s.raw) === fold(value))?.value || value,
    requestPickerDecision: () => window.atlanteRequestPickerDecision(picker),
    revise(add, remove) {
      const undo = [];
      let changedList = false;
      const removed = new Set(remove.map(fold));
      for (const slot of slots) {
        const entries = effective(slot);
        if (entries.some(([v]) => removed.has(fold(v)))) {
          const previous = slot.replacement;
          const selection = entries.filter(([v]) => !removed.has(fold(v)));
          slot.replacement = selection;
          changedList = true;
          undo.push(() => {
            if (slot.replacement !== selection) return false;
            slot.replacement = previous;
            return true;
          });
        }
      }
      const present = new Set(this.values().map(fold));
      for (const value of add) {
        const key = fold(value);
        const addition = proposedAdditions.get(key) || {uses: 0};
        // All active proposals that need this value share its addition.
        if (!present.has(key)) {
          addition.selection = [[value, value]];
          addition.slot = {added: true, raw: "", replacement: addition.selection};
          slots.push(addition.slot);
          present.add(key);
          changedList = true;
        }
        addition.uses++;
        proposedAdditions.set(key, addition);
        undo.push(() => {
          if (--addition.uses) return false;
          proposedAdditions.delete(key);
          const index = slots.indexOf(addition.slot);
          if (index < 0 || addition.slot.replacement !== addition.selection) return false;
          slots.splice(index, 1);
          return true;
        });
      }
      if (changedList) sync();
      return () => {
        const restored = undo.splice(0).map(restore => restore());
        if (restored.some(Boolean)) sync();
      };
    }
  };
  const tools = views.at(-1).tools;
  const add = button("Aggiungi " + article + noun, () => openPicker(null, add, tools));
  tools.append(add);
  if (parameter) tools.append(vocabLink());
  if (panel) {
    panel.previousElementSibling.hidden = true;
    panel.hidden = false;
  }
  const fieldLabel = input.previousElementSibling;
  bind(input, control);
  if (parameter) {
    const row = input.closest("[data-review-row]");
    const matrixId = input.id.replace("parametri_matrice_", "matrice_");
    row.addEventListener("input", ({target}) => {
      if (target.id !== matrixId) return;
      const caption = "Parametri · " + (target.value.trim() || "Matrice " + field.split("_").at(-1));
      for (const root of roots) root.setAttribute("aria-label", caption);
      fieldLabel.textContent = caption;
    });
  }
  render();
  return control;
};
