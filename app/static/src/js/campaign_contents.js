// The campaign lobby's Contents: tabs for its modules' jobs, maps, items, monsters and backgrounds, and a filter by
// module. The tab follows the address (#items, or the id of something inside a tab), so an editor's Back and Cancel
// return to the tab they came from.

function setup() {
  const section = document.getElementById('contents');
  if (!section) return;
  const tabs = Array.from(section.querySelectorAll('[role="tab"]'));
  const panels = tabs.map((tab) => document.getElementById(tab.getAttribute('aria-controls')));
  const filter = section.querySelector('[data-contents-filter]');
  const none = section.querySelector('[data-contents-none]');

  // A filtered panel with nothing left says so (a job hidden by the board's own chips doesn't count as filtered).
  function update() {
    const module = filter ? filter.value : '';
    let left = 0;
    let rows = 0;
    section.querySelectorAll('[data-module]').forEach((row) => {
      row.classList.toggle('is-filtered-out', Boolean(module) && row.dataset.module !== module);
    });
    const panel = panels.find((item) => !item.hidden);
    if (panel) {
      panel.querySelectorAll('[data-module]').forEach((row) => {
        rows += 1;
        if (!row.hidden && !row.classList.contains('is-filtered-out')) left += 1;
      });
    }
    if (none) none.hidden = !module || !rows || left > 0;
  }

  function select(tab) {
    tabs.forEach((item, index) => {
      const selected = item === tab;
      item.setAttribute('aria-selected', String(selected));
      item.tabIndex = selected ? 0 : -1;
      panels[index].hidden = !selected;
    });
    update();
  }

  function restore() {
    const id = decodeURIComponent(location.hash.slice(1));
    const target = id ? document.getElementById(id) : null;
    const panel = target && (panels.includes(target) ? target : target.closest('[role="tabpanel"]'));
    const tab = panel && section.contains(panel) ? tabs[panels.indexOf(panel)] : null;
    if (tab) select(tab);
    else if (!id) select(tabs[0]);
  }

  tabs.forEach((tab, index) => {
    tab.addEventListener('click', () => {
      select(tab);
      history.replaceState(null, '', '#' + tab.getAttribute('aria-controls'));
    });
    tab.addEventListener('keydown', (event) => {
      const next = {
        ArrowRight: tabs[(index + 1) % tabs.length],
        ArrowLeft: tabs[(index + tabs.length - 1) % tabs.length],
        Home: tabs[0],
        End: tabs[tabs.length - 1],
      }[event.key];
      if (!next) return;
      event.preventDefault();
      next.click();
      next.focus();
    });
  });
  filter?.addEventListener('change', update);
  // The job board's chips show and hide cards (on the document, after this): count again once they have.
  section.addEventListener('click', (event) => {
    if (event.target.closest('[data-job-filter]')) setTimeout(update);
  });
  window.addEventListener('hashchange', restore);
  restore();
  // On a link to the tab itself, the page shows the tabs, not the panel's top edge.
  if (location.hash && panels.some((panel) => '#' + panel.id === location.hash)) section.scrollIntoView();
}

if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', setup);
else setup();
