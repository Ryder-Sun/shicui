"use strict";

/* Small, fixed icon set for the workbench. Keep shapes here so every surface
   uses the same stroke, viewBox and accessible behavior. */
const ICONS = {
  plus: '<path d="M9 3v12M3 9h12"/>',
  queue: '<path d="M3 5.25h12M3 9h12M3 12.75h8"/>',
  library: '<rect x="3" y="3" width="5" height="5" rx="1"/><rect x="10" y="3" width="5" height="5" rx="1"/><rect x="3" y="10" width="5" height="5" rx="1"/><rect x="10" y="10" width="5" height="5" rx="1"/>',
  close: '<path d="m5 5 8 8M13 5l-8 8"/>',
  logout: '<path d="M10 3H4.5A1.5 1.5 0 0 0 3 4.5v9A1.5 1.5 0 0 0 4.5 15H10M9 9h6m0 0-2.5-2.5M15 9l-2.5 2.5"/>',
  arrowUpRight: '<path d="M5 13 13 5M7 5h6v6"/>',
};

window.hydrateIcons = () => {
  document.querySelectorAll("[data-icon]").forEach((slot) => {
    const name = slot.dataset.icon;
    if (!ICONS[name]) return;
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 18 18");
    svg.setAttribute("aria-hidden", "true");
    svg.classList.add("icon", `icon-${name}`);
    svg.innerHTML = ICONS[name];
    slot.replaceWith(svg);
  });
};
