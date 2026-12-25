// Home Assistant registers the mobile sheet with its lazy automation editor.
const sheetTag = () => ["ha-snap-bottom-sheet", "ha-resizable-bottom-sheet"]
  .find((tag) => customElements.get(tag));

export async function loadSheet(hass) {
  if (sheetTag()) return;
  try {
    if (!customElements.get("ha-panel-config")) {
      const main = document.querySelector("home-assistant")?.shadowRoot?.querySelector("home-assistant-main");
      const resolver = main?.shadowRoot?.querySelector("partial-panel-resolver");
      const config = Object.values(hass.panels).find((p) => p.component_name === "config");
      await resolver?.routerOptions?.routes?.[config?.url_path]?.load?.();
    }
    const panel = document.createElement("ha-panel-config");
    await panel.routerOptions?.routes?.automation?.load?.();
  } catch {
    // The form stays usable in the bottom-aligned card if the chunk is unavailable.
  }
}

export const drawerStyle = `
:host{position:relative;--drawer-width:clamp(360px,100% - 380px,var(--editor-width,560px))}
.drawer{position:absolute;inset:calc(var(--header-height,56px) + 16px + var(--safe-area-inset-top,0px)) 18px 16px auto;width:var(--drawer-width);max-width:calc(100% - 32px);transition:none;z-index:6;border:2px solid var(--primary-color);gap:0;padding:0;overflow:visible}
.drawer ha-dialog-header{flex:none;--ha-dialog-header-white-space:normal;--ha-dialog-header-title-height:auto}
.drawer .detail{display:flex;flex-direction:column;overflow:auto;overscroll-behavior:contain;flex:1;min-height:0;gap:16px;padding:18px;margin:0;max-width:none}
.drawer .detail>*{flex-shrink:0}
.drawer-actions{display:flex;align-items:center;flex:none;flex-wrap:wrap;gap:8px;margin:8px 16px 12px}
.drawer-actions>ha-button:last-child{margin-inline-start:auto}
.resize{position:absolute;inset:0 auto 0 -12px;width:24px;cursor:ew-resize;touch-action:none;display:grid;place-items:center;user-select:none;z-index:1}
.resize::after{content:"";width:6px;height:56px;background:var(--primary-color);border-radius:8px;box-shadow:0 0 0 2px var(--card-background-color)}
.resize:focus-visible::after{outline:2px solid var(--primary-text-color);outline-offset:3px}
.mobile-sheet{position:fixed;inset:auto 0 0;z-index:6;--ha-bottom-sheet-handle-padding:0px;--ha-bottom-sheet-surface-background:var(--card-background-color)}
:host([narrow]) .resize{display:none}
:host([narrow]) .drawer{inset:auto 0 0;width:100%;max-width:none;height:70dvh;border:0;border-radius:var(--ha-dialog-border-radius,16px) var(--ha-dialog-border-radius,16px) 0 0;overflow:hidden;padding-bottom:var(--safe-area-inset-bottom,0px)}
:host([narrow]) .mobile-sheet .drawer{position:static;flex:1;height:100%;min-height:0;padding-top:20px}
:host([narrow]) .drawer .detail{padding:12px}
`;

export function mountDrawer(panel, { el, iconButton }) {
  const close = iconButton("Fermer", "close", () => panel.closeDetail());
  close.slot = "navigationIcon";
  const title = el("span", "", panel.detail.title);
  title.slot = "title";
  const header = el("ha-dialog-header", "", close, title);
  header.setAttribute("show-border", "");
  const handle = el("div", "resize");
  handle.tabIndex = 0;
  handle.role = "separator";
  handle.setAttribute("aria-label", "Largeur du volet");
  handle.setAttribute("aria-orientation", "vertical");
  const body = el("div", "detail ha-scrollbar");
  const actions = panel.detail.apply
    ? el("div", "drawer-actions", panel.detail.secondaryAction, panel.validateButton)
    : null;
  const card = el("ha-card", "drawer", handle, header, body, actions);
  card.role = "dialog";
  card.ariaModal = "false";
  card.ariaLabel = panel.detail.title;
  card.setAttribute("outlined", "");
  const width = () => card.getBoundingClientRect().width;
  const resize = (size) => {
    const max = Math.max(360, panel.clientWidth - 380);
    const value = Math.max(360, Math.min(Math.round(size), max));
    panel.style.setProperty("--editor-width", value + "px");
    handle.ariaValueNow = String(value);
    handle.ariaValueMin = "360";
    handle.ariaValueMax = String(max);
  };
  handle.onpointerdown = (event) => {
    if (event.button !== 0) return;
    handle.setPointerCapture(event.pointerId);
    const start = width() + event.clientX;
    handle.onpointermove = (e) => resize(start - e.clientX);
  };
  handle.onlostpointercapture = () => (handle.onpointermove = null);
  handle.onkeydown = (event) => {
    if (!["ArrowLeft", "ArrowRight"].includes(event.key)) return;
    event.preventDefault();
    resize(width() + (event.key === "ArrowLeft" ? 24 : -24));
  };
  handle.ondblclick = () => resize(560);
  card.onkeydown = (event) => {
    if (event.key !== "Escape" || event.defaultPrevented || panel.detail.modified) return;
    if (event.composedPath().some((n) => n.matches?.('ha-dropdown[open],ha-select[open],[aria-expanded="true"][role="combobox"]'))) return;
    event.stopPropagation();
    panel.closeDetail();
  };
  let sheet;
  function place() {
    const tag = panel.narrow && sheetTag();
    if (tag && !sheet) {
      sheet = el(tag, "mobile-sheet", card);
      sheet.label = card.ariaLabel;
      if (panel.detail.expanded) sheet.snapTo?.("full");
      sheet.dismissable = !panel.detail.modified;
      sheet.addEventListener("bottom-sheet-closed", (e) => {
        if (e.target === sheet && sheet.isConnected) panel.closeDetail();
      });
      panel.shadowRoot.append(sheet);
    } else if (!tag) {
      sheet?.remove();
      sheet = null;
      panel.shadowRoot.append(card);
      if (!panel.narrow) {
        handle.ariaValueMin = "360";
        handle.ariaValueMax = String(Math.max(360, panel.clientWidth - 380));
        handle.ariaValueNow = String(Math.round(width()));
      }
    }
    requestAnimationFrame(() => { if (close.isConnected) close.focus({ preventScroll: true }); });
  }
  place();
  return {
    body, place,
    setTitle(value) {
      title.textContent = card.ariaLabel = value;
      if (sheet) sheet.label = value;
    },
    protect() { if (sheet) sheet.dismissable = false; },
    remove() {
      (sheet || card).remove();
    },
  };
}
