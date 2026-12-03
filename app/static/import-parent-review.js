/* Several recognized towns can need the same change to a declared province. */
window.atlanteParentReview = (panel, row, model, inputFor) => {
  const key = value => value.trim().toLocaleLowerCase("it");
  const names = new Intl.ListFormat("it");
  const list = field => inputFor(field).listReview;
  const element = (tag, text, className) => {
    const node = document.createElement(tag);
    node.textContent = text;
    if (className) node.className = className;
    return node;
  };
  const box = panel.querySelector(".parent-options");
  const heading = panel.querySelector(".import-field-heading");
  let restore = [];
  function render() {
    const members = model.members.filter(member => list(model.field).at(member.slot)
      .some(value => key(value) === key(member.value)));
    const labels = names.format(members.map(m => m.label));
    const child = model.field === "area_comune"
      ? (members.length === 1 ? "comune riconosciuto" : "comuni riconosciuti")
      : (members.length === 1 ? "provincia riconosciuta" : "province riconosciute");
    panel.querySelector("[data-parent-members]").textContent = labels
      ? members.length + " " + child + " · " + labels
      : "Le voci interessate sono state modificate.";
    box.replaceChildren();
    const available = model.options.map(option => option.map(change => {
      const field = list(change.field);
      const current = field.values();
      const present = new Set(current.map(key));
      const add = change.add.filter(v => !present.has(key(v)));
      const remove = change.remove.map(field.canonical).filter(v => present.has(key(v)));
      const after = [...current.filter(v => !remove.some(r => key(r) === key(v))), ...add];
      return {...change, requiredAdd: change.add, add, remove, after};
    }));
    // A choice that is already satisfied resolves the conflict, including a manual parent edit.
    const complete = !members.length || available.some(option => option.every(c => !c.add.length && !c.remove.length));
    panel.dataset.correctionState = complete ? "draft" : "error";
    setFieldHeading(heading, panel.dataset.correctionState);
    const options = complete ? [model.columns.map(c => ({...c, after:list(c.field).values()}))] : available;
    for (const option of options) {
      const childEdited = ["area_comune",model.field].some(field => {
        const input = inputFor(field);
        return input && input.value !== input.defaultValue;
      });
      if (!complete && options.length > 1 && childEdited && option.some(c => c.remove.length)) continue;
      const group = element("div", "", "parent-option");
      for (const change of option) {
        const original = model.columns.find(column => column.field === change.field);
        const comparison = element("div", "", "list-value-comparison");
        const before = element("div", "");
        before.append(element("small", "Valore nel file · " + original.label, "list-caption"),
          element("strong", original.original || "—", "list-original"));
        const after = element("div", "", "list-proposal");
        after.append(element("small", (complete ? "Valore in bozza · " : "Proposta · ") + original.label, "list-caption"),
          element("strong", change.after.join(" | ") || "—"));
        comparison.append(before, after);
        group.append(comparison);
      }
      if (!complete) {
        const actions = option.flatMap(c => {
          if (c.remove.length) return ["Sostituisci " + names.format(c.remove) + (c.add.length ? " con " + names.format(c.add) : "")];
          return c.add.length ? ["Aggiungi " + names.format(c.add)] : [];
        });
        const apply = element("button", actions.join(" · "), "button button-secondary");
        apply.type = "button";
        apply.addEventListener("click", () => {
          const changes = option.map(change => ({change, editor: list(change.field)}));
          if (changes.some(({editor}) => editor.requestPickerDecision())) return;
          restore.push(...changes.map(({change, editor}) => ({
            editor, revert: editor.revise(change.requiredAdd, change.remove),
          })));
          render();
          panel.focus({preventScroll:true});
        });
        group.append(apply);
      }
      box.append(group);
    }
    if (restore.length) {
      const undo = element("button", "Annulla", "list-text-action");
      undo.type = "button";
      undo.addEventListener("click", () => {
        if (restore.some(({editor}) => editor.requestPickerDecision())) return;
        const changes = restore.reverse();
        restore = [];
        changes.forEach(({revert}) => revert());
        render();
        panel.focus({preventScroll:true});
      });
      box.append(undo);
    }
  }
  panel.tabIndex = -1;
  row.addEventListener("input", ({target}) => {
    if (target.matches("textarea[data-manual-check]") && target.id.includes(":area_")) render();
  });
  render();
};
