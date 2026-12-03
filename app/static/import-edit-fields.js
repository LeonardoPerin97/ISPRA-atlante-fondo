(() => {
  const fold = (value) => value.normalize("NFKD").replace(/\p{M}/gu, "")
    .toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
  const split = (value) => value.split(/[;,|]/).map((item) => item.trim()).filter(Boolean);
  const fieldName = (input) => input.id.split(":").at(-1);
  const category = (field) => {
    if (/^parametri_matrice_\d+$/.test(field)) return "parametri";
    if (/^matrice_\d+$/.test(field) || field === "rimuovi_matrici") return "matrici";
    if (["tipologia_documento", "tipo_fondo", "area_regione", "area_provincia", "area_comune"].includes(field)) {
      return field;
    }
    return "";
  };
  const make = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
  };

  window.atlanteEditFields = (form) => {
    const pending = new WeakMap();
    let loading;
    const vocabulary = () => {
      loading ??= fetch(form.dataset.editorVocabulary).then((response) => {
        if (!response.ok) throw new Error("Vocabolari temporaneamente indisponibili");
        return response.json();
      }).then(({options, aliases}) => new Map(Object.entries(options).map(([group, items]) => {
        const choices = items.map(([value, label, code]) => ({
          value, label, code, search: fold([label, value, code].filter(Boolean).join(" ")),
          exact: new Set([label, value, code].filter(Boolean).map(fold)),
        }));
        const find = new Map(choices.flatMap((choice) =>
          [choice.value, choice.label, choice.code].filter(Boolean).map((value) => [fold(value), choice])
        ));
        for (const [alias, value] of Object.entries(aliases[group] || {})) {
          if (value === null) {
            find.set(fold(alias), {value: ""});
            continue;
          }
          const choice = find.get(fold(value));
          if (choice) {
            const term = fold(alias);
            find.set(term, choice);
            choice.exact.add(term);
            choice.search += " " + term;
          }
        }
        return [group, {choices, find}];
      }))).catch((error) => { loading = null; throw error; });
      return loading;
    };

    const bind = (input, control) => {
      const label = input.previousElementSibling;
      control.id = input.id + "-control";
      control.setAttribute("data-editor-control", "");
      label.htmlFor = control.id;
      input.hidden = true;
      input.after(control);
    };

    const setValue = (input, value) => {
      const field = fieldName(input);
      input.value = !value && input.closest("[data-review-row]").dataset.operation === "modifica"
        && !/^matrice_\d+$/.test(field) && field !== "rimuovi_matrici" ? "[SVUOTA]" : value;
      input.dispatchEvent(new Event("input", {bubbles: true}));
    };

    const single = (input, value, choices, find) => {
      const select = make("select");
      select.add(new Option("Non indicato", ""));
      for (const choice of choices) select.add(new Option(choice.label, choice.value));
      const matched = value && find.get(fold(value));
      if (value && !matched) {
        const original = new Option(value + " · Valore nel file", value);
        original.disabled = true;
        select.add(original, 1);
      }
      select.value = matched ? matched.value : value;
      select.addEventListener("change", () => setValue(input, select.value));
      bind(input, select);
      return select;
    };

    const multi = (input, value, caption, choices, find) => {
      const field = fieldName(input);
      const menu = make("details", "import-choice");
      const summary = make("summary", "multi-select-trigger");
      const summaryText = make("span", "multi-select-summary");
      const chevron = make("span", "multi-select-chevron", "⌄");
      chevron.setAttribute("aria-hidden", "true");
      summary.append(summaryText, chevron);
      const search = make("input");
      search.type = "search";
      search.placeholder = "Cerca";
      search.setAttribute("aria-label", "Cerca " + caption.toLowerCase());
      const panel = make("div", "import-choice-panel");
      const items = make("div", "multi-select-options");
      items.setAttribute("role", "group");
      items.setAttribute("aria-label", caption);
      const help = make("p", "import-help");
      help.setAttribute("role", "status");
      panel.append(search, items, help);
      menu.append(summary, panel);

      const tokens = field === "tipo_fondo" && /\bnaturale\b.*\bantropico\b|\bantropico\b.*\bnaturale\b/.test(fold(value))
        ? ["naturale", "antropico"] : split(value);
      const selected = new Map(tokens.map((token) => {
        const choice = find.get(fold(token)) || {value: token, label: token, unlisted: true};
        return [choice.value, choice];
      }));
      const updateSummary = () => {
        summaryText.textContent = selected.size === 0 ? "Scegli…" : selected.size > 2
          ? selected.size + " selezionati" : Array.from(selected.values(), (choice) => choice.label).join(", ");
        summary.setAttribute("aria-label", caption + " · " + summaryText.textContent);
      };
      const render = (focusValue) => {
        const terms = fold(search.value).split(" ").filter(Boolean);
        const matches = choices.filter((choice) => !selected.has(choice.value)
          && terms.every((term) => choice.search.includes(term)));
        const visible = [...selected.values(), ...matches.slice(0, 60)];
        items.replaceChildren();
        let focus;
        for (const choice of visible) {
          const label = make("label", "multi-select-option");
          const check = make("input");
          check.type = "checkbox";
          check.value = choice.value;
          check.checked = selected.has(choice.value);
          if (choice.value === focusValue) focus = check;
          label.classList.toggle("is-checked", check.checked);
          label.append(check, make("span", "", choice.label + (choice.unlisted ? " · Valore nel file" : "")));
          items.append(label);
        }
        help.textContent = visible.length === 0 ? "Nessun valore trovato." :
          matches.length > 60 ? "Affina la ricerca per vedere gli altri valori." : "";
        if (focusValue) (focus || search).focus({preventScroll: true});
      };
      items.addEventListener("change", ({target}) => {
        if (target.checked) selected.set(target.value, find.get(fold(target.value)));
        else selected.delete(target.value);
        setValue(input, [...selected.keys()].join(" | "));
        updateSummary();
        render(target.value);
      });
      search.addEventListener("input", () => render());
      menu.addEventListener("toggle", () => { if (menu.open) render(); });
      updateSummary();
      bind(input, menu);
      return menu;
    };

    const enhance = (input) => {
      if (pending.has(input)) return pending.get(input);
      const field = fieldName(input);
      const group = category(field);
      if (group.startsWith("area_") || group === "parametri") {
        const panel = document.getElementById("list-" + input.id);
        const control = window.atlanteListReview({
          input, panel, group, field, fold, make, bind, setValue,
          vocabularyUrl: form.dataset.vocabularyHome,
          choices: async () => (await vocabulary()).get(group).choices,
          relatedList: (name) => {
            const other = document.getElementById(input.id.slice(0, -field.length) + name);
            enhance(other);
            return other.listReview;
          },
        });
        pending.set(input, Promise.resolve(control));
        return pending.get(input);
      }
      if (field === "anno") {
        const year = make("input");
        year.type = "number";
        year.inputMode = "numeric";
        year.value = input.value === "[SVUOTA]" ? "" : input.value;
        year.addEventListener("input", () => setValue(input, year.value));
        bind(input, year);
        pending.set(input, Promise.resolve(year));
        return pending.get(input);
      }
      if (!group) return Promise.resolve(input);
      const caption = input.previousElementSibling.textContent.replace("Nuovo valore per ", "");
      const ready = vocabulary().then((entries) => {
        const value = input.value === "[SVUOTA]" ? "" : input.value;
        let {choices, find} = entries.get(group);
        if (field === "rimuovi_matrici") {
          const existing = JSON.parse(input.closest("[data-import-editors]").dataset.existingMatrices);
          choices = existing.map((name) => ({value: name, label: name, search: fold(name)}));
          find = new Map(choices.map((choice) => [fold(choice.value), choice]));
        }
        return field === "tipologia_documento" || /^matrice_\d+$/.test(field)
          ? single(input, value, choices, find) : multi(input, value, caption, choices, find);
      }).catch(() => input);
      pending.set(input, ready);
      return ready;
    };
    return enhance;
  };
})();
