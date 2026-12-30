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
:host{position:relative}
.drawer{position:absolute;inset:calc(var(--header-height,56px) + 16px + var(--safe-area-inset-top,0px)) 24px 16px auto;
  width:var(--drawer-width,560px);max-width:calc(100vw - 64px);z-index:6;gap:0;padding:0;overflow:visible;
  --ha-card-border-radius:var(--ha-dialog-border-radius,var(--ha-border-radius-2xl,14px));
  border:2px solid var(--primary-color,#03a9f4);border-radius:var(--ha-card-border-radius);transition:none;overscroll-behavior:contain}
.drawer ha-dialog-header{flex:none;--ha-dialog-header-white-space:normal;--ha-dialog-header-title-height:auto}
.drawer .detail{display:flex;flex-direction:column;overflow:auto;overscroll-behavior:contain;flex:1;min-height:0;gap:16px;padding:18px;margin:0;max-width:none}
.drawer .detail>*{flex-shrink:0}
.drawer-actions{display:flex;align-items:center;flex:none;flex-wrap:wrap;gap:8px;margin:8px 16px 12px}
.drawer-actions>ha-button:last-child{margin-inline-start:auto}
.resize{position:absolute;inset-block:var(--ha-card-border-radius);inset-inline-start:-12px;width:24px;
  cursor:ew-resize;touch-action:none;display:flex;align-items:center;justify-content:center;user-select:none;z-index:7}
.resize::after{content:"";width:4px;height:100%;border-radius:var(--ha-border-radius-pill,999px);
  background:var(--primary-color,#03a9f4);opacity:0;transform:scaleX(0);
  transition:opacity 180ms ease-in-out,transform 180ms ease-in-out}
.resize:is(:hover,:focus-visible,.is-resizing)::after{opacity:1;transform:scaleX(1)}
.resize:focus-visible{outline:none}
.mobile-sheet{position:fixed;inset:auto 0 0;z-index:6;--ha-bottom-sheet-handle-padding:0px;--ha-bottom-sheet-surface-background:var(--card-background-color)}
:host([narrow]) .resize{display:none}
:host([narrow]) .drawer{inset:auto 0 0;width:100%;max-width:none;height:70dvh;border:0;border-radius:var(--ha-dialog-border-radius,16px) var(--ha-dialog-border-radius,16px) 0 0;overflow:hidden;padding-bottom:var(--safe-area-inset-bottom,0px)}
:host([narrow]) .mobile-sheet .drawer{position:static;flex:1;height:100%;min-height:0;padding-top:20px}
:host([narrow]) .drawer .detail{padding:12px}
`;

function setupResize(panel, drawer, handle, sideBySide) {
  const defaultWidth = sideBySide ? 408 : 560;
  let max;
  const resize = (width) => {
    const value = Math.max(360, Math.min(Math.round(width), max));
    // When inspecting a decision, leave the entire timeline in reach.
    if (sideBySide) panel.page.style.paddingInlineEnd = panel.clientWidth >= 740 ? value + 20 + "px" : "";
    drawer.style.setProperty("--drawer-width", value + "px");
    handle.ariaValueNow = String(value);
    return value;
  };
  const fit = () => {
    // Alert Manager leaves room for the page on wide screens.
    const available = sideBySide || window.innerWidth > 1000 ? panel.clientWidth - 384 : window.innerWidth - 64;
    max = Math.max(360, Math.min(800, available));
    handle.ariaValueMax = String(max);
    resize(panel.drawerWidth ?? defaultWidth);
  };
  handle.ariaValueMin = "360";
  handle.onpointerdown = (event) => {
    if (!event.isPrimary || event.button !== 0) return;
    event.preventDefault();
    handle.setPointerCapture(event.pointerId);
    handle.classList.add("is-resizing");
    const start = drawer.getBoundingClientRect().width + event.clientX;
    handle.onpointermove = (move) => {
      if (move.pointerId === event.pointerId) panel.drawerWidth = resize(start - move.clientX);
    };
  };
  handle.onlostpointercapture = () => {
    handle.classList.remove("is-resizing");
    handle.onpointermove = null;
  };
  handle.onkeydown = (event) => {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    panel.drawerWidth = resize(drawer.offsetWidth + (event.key === "ArrowLeft" ? 16 : -16));
  };
  handle.ondblclick = () => {
    panel.drawerWidth = defaultWidth;
    fit();
  };
  fit();
  const observer = new ResizeObserver(fit);
  observer.observe(panel);
  return observer;
}

export function mountDrawer(panel, { el, iconButton }, detail = panel.detail) {
  const dismiss = detail.onClose || (() => panel.closeDetail());
  const close = iconButton("Fermer", "close", dismiss);
  close.slot = "navigationIcon";
  const title = el("span", "", detail.title);
  title.slot = "title";
  const header = el("ha-dialog-header", "", close, title);
  header.setAttribute("show-border", "");
  if (detail.headerAction) {
    detail.headerAction.slot = "actionItems";
    header.append(detail.headerAction);
  }
  const handle = el("div", "resize");
  handle.tabIndex = 0;
  handle.role = "separator";
  handle.setAttribute("aria-label", "Largeur du volet");
  handle.setAttribute("aria-orientation", "vertical");
  const body = el("div", "detail ha-scrollbar");
  const actions = detail.apply
    ? el("div", "drawer-actions", detail.secondaryAction, panel.validateButton)
    : null;
  const card = el("ha-card", "drawer", handle, header, body, actions);
  card.role = "dialog";
  card.ariaModal = "false";
  card.ariaLabel = detail.title;
  card.setAttribute("outlined", "");
  let resize;
  card.onkeydown = (event) => {
    if (event.key !== "Escape" || event.defaultPrevented || detail.modified) return;
    if (event.composedPath().some((n) => n.matches?.('ha-dropdown[open],ha-select[open],[aria-expanded="true"][role="combobox"]'))) return;
    event.stopPropagation();
    dismiss();
  };
  let sheet;
  function stopResize() {
    resize?.disconnect();
    if (detail.sideBySide) panel.page.style.paddingInlineEnd = "";
  }
  function place() {
    stopResize();
    const tag = panel.narrow && sheetTag();
    if (tag && !sheet) {
      sheet = el(tag, "mobile-sheet", card);
      sheet.label = card.ariaLabel;
      if (detail.expanded) sheet.snapTo?.("full");
      sheet.dismissable = !detail.modified;
      sheet.addEventListener("bottom-sheet-closed", (e) => {
        if (e.target === sheet && sheet.isConnected) dismiss();
      });
      panel.shadowRoot.append(sheet);
    } else if (!tag) {
      sheet?.remove();
      sheet = null;
      panel.shadowRoot.append(card);
      if (!panel.narrow) resize = setupResize(panel, card, handle, detail.sideBySide);
    }
    requestAnimationFrame(() => {
      if (close.isConnected && !card.contains(panel.shadowRoot.activeElement))
        close.focus({ preventScroll: true });
    });
  }
  place();
  return {
    card, header, body, place, close,
    setTitle(value) {
      title.textContent = card.ariaLabel = value;
      if (sheet) sheet.label = value;
    },
    protect() { if (sheet) sheet.dismissable = false; },
    remove() {
      stopResize();
      (sheet || card).remove();
    },
  };
}
