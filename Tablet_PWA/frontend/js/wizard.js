import { api } from "./api.js";
import { wizard, chargesTotal, grandTotal, setsTotal, peso } from "./state.js";
import { toast, escapeHtml, statusPill, openModal, closeModal, confirmWithSlider } from "./views.js";
import { icon } from "./icons.js";
import { getTheme, toggleTheme } from "./app.js";
import { mountLottie } from "./lottie-helper.js";
import { openLiveDbConfigModal } from "./settings.js";

const STEPS = [
  { step: 1, label: "Customer", title: "Customer Info", subtitle: "Enter client contact details" },
  { step: 2, label: "Event & Package", title: "Event & Package", subtitle: "Set event schedule, guest count & choose package" },
  { step: 3, label: "Menu", title: "Menu", subtitle: "Mix & match buffet menu items" },
  { step: 4, label: "Charges", title: "Add-ons & Charges", subtitle: "Select optional equipment & adjustments" },
  { step: 5, label: "Billing", title: "Billing & Payment", subtitle: "Set down payment & payment method" },
  { step: 6, label: "Preview", title: "Preview & Confirm", subtitle: "Review and place booking" },
  { step: 7, label: "Terms", title: "Terms & Conditions", subtitle: "Review and accept our terms of service" },
  { step: 8, label: "Survey", title: "Survey & Confirm", subtitle: "Tell us how you heard about us, then confirm your booking" },
];

const SURVEY_OPTIONS = [
  { value: "previous_client", label: "Previous Client / Rebooking" },
  { value: "word_of_mouth", label: "Word of Mouth / Personal Referral (Friend, Family, Colleague, or Business Partner)" },
  { value: "social_media", label: "Social Media (Facebook, Instagram, TikTok, LinkedIn, YouTube)" },
  { value: "search_engine", label: "Search Engine (Google, Bing, Yahoo search results)" },
  { value: "online_advertising", label: "Online Advertising or Media (Paid online ads, sponsored posts, news articles, or blogs)" },
  { value: "events_local_community", label: "Events & Local Community (Trade show, local event, flyer, or offline feature)" },
  { value: "online_reviews", label: "Online Reviews & Recommendations (Google Reviews, Yelp, online forums, or review sites)" },
];

const OCCASIONS = [
  "Food Set",
  "Food Packs",
  "Birthday Party",
  "Wedding Reception",
  "Debut (18th / 21st)",
  "Anniversary Celebration",
  "Corporate Event / Seminar",
  "Christening / Baptism",
  "Graduation Party",
  "Thanksgiving Gathering",
  "Holiday / Christmas Party",
  "Family Reunion",
  "Funeral / Wake Service",
  "Other Special Event",
];

const UPSELLS = [
  { name: "Lechon Platter", price: 6500 },
  { name: "Dessert Bar", price: 3500 },
  { name: "Juice / Iced-tea Station", price: 2000 },
  { name: "Floral Backdrop", price: 4500 },
  { name: "Sound System", price: 3000 },
];

function setSelectionsTotalQty(draft) {
  return (draft.setSelections || []).reduce((sum, s) => sum + Number(s.quantity || 0), 0);
}

export function isFoodSet(name) {
  if (!name) return false;
  const n = String(name).trim().toLowerCase();
  return (
    n.includes("food set") ||
    n.includes("food pack") ||
    n.includes("foodset") ||
    n.includes("foodpack") ||
    n.includes("set of dish") ||
    n.startsWith("set ") ||
    n.includes(" set")
  );
}

export function isFoodService(name) {
  if (!name) return false;
  const n = String(name).trim().toLowerCase();
  return (
    n.includes("food and service") ||
    n.includes("food & service") ||
    n.includes("food and services") ||
    n.includes("food & services") ||
    n.includes("foodservice")
  );
}

let root = null;
let packagesCache = [];
let foodSetsCache = [];
let foodServicesCache = [];
let menuGroupedCache = {};
let occasionsCache = [];
let lastCreatedOrder = null;
window.__clearWizardCaches = () => {
  packagesCache = [];
  foodSetsCache = [];
  foodServicesCache = [];
  menuGroupedCache = {};
  occasionsCache = [];
};

// Attaches `.inclusions` (checklist perks, e.g. "Unlimited Rice") to each
// package so card templates can render it synchronously instead of a
// per-card description paragraph. Best-effort — falls back silently.
async function attachPackageInclusions(pkgs) {
  try {
    await Promise.all(pkgs.map(async (p) => {
      try { p.inclusions = await api.getPackageInclusions(p.id); } catch (_) { p.inclusions = []; }
    }));
  } catch (_) {}
  return pkgs;
}

async function refreshVisiblePackageCards() {
  if (!root || wizard.step !== 2) return;
  const grid = root.querySelector("#pkg-grid");
  if (!grid) return;

  const pkgs = await attachPackageInclusions(await api.getPackages());
  packagesCache = pkgs.filter((p) => !p.is_set && !p.is_food_service);
  foodServicesCache = pkgs.filter((p) => p.is_food_service);
  const activeList = wizard.draft.flowType === "food_service" ? foodServicesCache : packagesCache;

  for (const p of activeList) {
    const card = grid.querySelector(`.select-card[data-id="${p.id}"]`);
    const wrap = card?.querySelector(".kiosk-card-img-wrap");
    if (!wrap) continue;

    const badge = wrap.querySelector(".kiosk-card-badge");
    const placeholder = wrap.querySelector(".kiosk-card-placeholder");
    let img = wrap.querySelector("img.kiosk-card-img");

    if (p.image) {
      if (!img) {
        img = document.createElement("img");
        img.className = "kiosk-card-img";
        wrap.insertBefore(img, badge || null);
      }
      img.src = p.image;
      img.alt = p.name || "Package";
      if (placeholder) placeholder.remove();
    } else if (img) {
      img.remove();
    }
  }
}

window.__onMasterDataUpdated = () => {
  refreshVisiblePackageCards().catch(() => {});
};

function mergeAddress(currentInput, selectedSuggestion) {
  const input = (currentInput || "").trim();
  if (!input) return selectedSuggestion;

  if (input.toLowerCase().includes(selectedSuggestion.toLowerCase())) {
    return input;
  }

  const tokens = selectedSuggestion.split(",").map((t) => t.trim().toLowerCase());
  let streetPart = input;
  for (const token of tokens) {
    const idx = streetPart.toLowerCase().indexOf(token);
    if (idx !== -1) {
      streetPart = streetPart.substring(0, idx).trim();
      break;
    }
  }

  streetPart = streetPart.replace(/[,/\-]+$/, "").trim();

  if (streetPart && streetPart.length > 1) {
    return `${streetPart}, ${selectedSuggestion}`;
  }

  return selectedSuggestion;
}

export function mountWizard(container) {
  root = container;
  document.body.classList.add("wizard-mode");
  wizard.reset();
  render();
}

function confirmCancelOrder() {
  openModal({
    id: "cancel-order-modal",
    title: `${icon("alertTriangle")} Discard Draft Order?`,
    bodyHtml: `
      <div style="text-align:center; padding:16px 8px 10px;">
        <div id="discard-lottie-icon" style="width:72px; height:72px; border-radius:50%; background:rgba(239,68,68,0.15); color:var(--danger); display:inline-flex; align-items:center; justify-content:center; margin-bottom:16px; overflow:hidden;">
          ${icon("trash")}
        </div>
        <div id="discard-lottie-msg" style="margin-bottom:6px;">
          <p style="font-size:16px; font-weight:700; color:var(--text); margin:0 0 8px;">Are you sure you want to discard this order?</p>
          <p style="font-size:13.5px; color:var(--text-muted); line-height:1.5; margin:0;">
            All current customer information, package choices, and custom menu dishes will be reset.
          </p>
        </div>
      </div>
    `,
    footerHtml: `
      <button class="btn btn-secondary" data-close>Keep Editing</button>
      <button class="btn btn-danger" id="modal-confirm-discard" style="position:relative; overflow:hidden;">
        <span id="discard-yes-icon-wrap" style="display:inline-flex; align-items:center; justify-content:center; width:20px; height:20px; vertical-align:middle; margin-right:4px; overflow:hidden;">${icon("trash")}</span>
        Yes, Discard Order
      </button>
    `,
  });

  const modal = document.getElementById("cancel-order-modal");

  // Lottie animation on the trash icon circle
  const discardIconEl = modal.querySelector("#discard-lottie-icon");
  if (discardIconEl) {
    mountLottie(discardIconEl, "toast-error", { loop: true, speed: 0.7 });
  }

  // Lottie animation on the "Yes" button icon
  const yesIconEl = modal.querySelector("#discard-yes-icon-wrap");
  if (yesIconEl) {
    mountLottie(yesIconEl, "toast-error", { loop: true, speed: 0.9 });
  }

  // Entrance animation on the message container
  const msgEl = modal.querySelector("#discard-lottie-msg");
  if (msgEl) {
    msgEl.style.animation = "slideUpFade 0.4s cubic-bezier(0.16,1,0.3,1) both";
  }

  modal.querySelector("#modal-confirm-discard").addEventListener("click", () => {
    closeModal("cancel-order-modal");
    document.body.classList.remove("wizard-mode");
    window.dispatchEvent(new CustomEvent("kiosk:home"));
  });
}

function render() {
  const currentStep = STEPS.find((s) => s.step === wizard.step) || STEPS[0];
  const currentTheme = getTheme();

  root.innerHTML = `
    <div class="wizard-shell">
      <header class="wizard-sticky-header">
        <div class="wizard-top-nav">
          <div class="wizard-brand-wrap">
            <img src="icons/logo.png" alt="Jayraldine's Catering" class="wizard-brand-logo" style="width:48px; height:48px; min-width:48px; border-radius:10px; object-fit:cover; border:1.5px solid rgba(255,255,255,0.4); box-shadow:0 4px 12px rgba(0,0,0,0.25); display:block;" title="Jayraldine's Catering">
            <div class="wizard-step-info">
              <h2>Step ${wizard.step} — ${escapeHtml(currentStep.title)}</h2>
              <p>${escapeHtml(currentStep.subtitle)}</p>
            </div>
          </div>
          <div class="wizard-top-actions">
            <button class="icon-btn theme-toggle-btn" id="wiz-theme-btn" title="${currentTheme === "light" ? "Switch to Dark Mode" : "Switch to Light Mode"}">
              ${currentTheme === "light" ? icon("moon") : icon("sun")}
            </button>
            <button class="icon-btn" id="wiz-fullscreen-btn" title="Toggle Fullscreen">${icon("fullscreen")}</button>
            <button class="btn btn-danger" id="wiz-cancel-btn">Cancel Order</button>
          </div>
        </div>
        <div class="timeline-stepper">
          ${STEPS.map((s, i) => {
            const isActive = s.step === wizard.step;
            const isDone = s.step < wizard.step;
            const cls = isActive ? "active" : isDone ? "done" : "";
            const circleContent = isDone ? icon("check") : s.step;
            return `
              <div class="timeline-step ${cls}" data-goto-step="${s.step}">
                <div class="timeline-node">
                  <div class="timeline-circle">${circleContent}</div>
                </div>
                <div class="timeline-label">${escapeHtml(s.label)}</div>
              </div>
              ${i < STEPS.length - 1 ? `<div class="timeline-connector ${isDone ? "done" : ""}"></div>` : ""}
            `;
          }).join("")}
        </div>
      </header>

      <div class="wizard-content-wrap">
        <div class="wizard-grid-layout">
          <div class="card wizard-step-card" id="wizard-step-card" style="animation: slideUpFade 0.3s cubic-bezier(0.16,1,0.3,1);">
            <div class="wizard-step-body" id="wizard-step-body"></div>
            <div class="wizard-step-footer" id="wizard-step-footer"></div>
          </div>
          <div class="card card-elevated" id="wizard-cart"></div>
        </div>
      </div>
    </div>
  `;

  document.getElementById("wiz-theme-btn").addEventListener("click", () => {
    toggleTheme();
    const isLight = getTheme() === "light";
    document.getElementById("wiz-theme-btn").innerHTML = isLight ? icon("moon") : icon("sun");
  });

  document.getElementById("wiz-fullscreen-btn").addEventListener("click", () => {
    if (!document.fullscreenElement) {
      document.documentElement.requestFullscreen?.().catch(() => {});
    } else {
      document.exitFullscreen?.().catch(() => {});
    }
  });

  document.getElementById("wiz-cancel-btn").addEventListener("click", confirmCancelOrder);

  root.querySelectorAll("[data-goto-step]").forEach((el) => {
    el.addEventListener("click", () => {
      const targetStep = Number(el.dataset.gotoStep);
      if (targetStep < wizard.step) {
        wizard.step = targetStep;
        render();
      }
    });
  });

  const headerEl = root.querySelector(".wizard-sticky-header");
  if (headerEl) {
    const updateHeaderH = () => {
      const h = headerEl.getBoundingClientRect().height || headerEl.offsetHeight || 132;
      document.documentElement.style.setProperty("--wiz-header-h", `${Math.round(h)}px`);
    };
    updateHeaderH();
    requestAnimationFrame(updateHeaderH);
    window.addEventListener("resize", updateHeaderH, { passive: true });
    if (window.ResizeObserver) {
      new ResizeObserver(updateHeaderH).observe(headerEl);
    }
  }

  renderStep();
  renderCart();

  const stepBodyEl = document.getElementById("wizard-step-body");
  if (stepBodyEl) {
    stepBodyEl.scrollTop = 0;
  }
  window.scrollTo({ top: 0, left: 0, behavior: "instant" });
  document.documentElement.scrollTop = 0;
  document.body.scrollTop = 0;
}

function wireCartSwipeToRemove(cart) {
  const d = wizard.draft;

  const attachSwipeRow = (wrapper, onRemove) => {
    const content = wrapper.querySelector(".cart-dish-row-content");
    const removeBtn = wrapper.querySelector(".cart-dish-reveal-action");
    if (!content) return;

    const executeRemovalWithAnimation = () => {
      if (wrapper.classList.contains("is-removing")) return;
      wrapper.classList.add("is-removing");
      content.style.transform = "translateX(-100%)";
      setTimeout(() => {
        onRemove();
      }, 200);
    };

    if (removeBtn) {
      removeBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        executeRemovalWithAnimation();
      });
    }

    let startX = 0;
    let startY = 0;
    let currentX = 0;
    let isTracking = false;
    let isHorizontal = false;
    let isOpen = false;

    const snapTo = (x) => {
      content.style.transition = "transform 0.22s cubic-bezier(0.16, 1, 0.3, 1)";
      content.style.transform = `translateX(${x}px)`;
      isOpen = (x === -80);
    };

    content.addEventListener("click", (e) => {
      if (isOpen) {
        e.stopPropagation();
        snapTo(0);
      }
    });

    content.addEventListener("touchstart", (e) => {
      if (e.touches.length !== 1) return;
      startX = e.touches[0].clientX;
      startY = e.touches[0].clientY;
      currentX = startX;
      isTracking = true;
      isHorizontal = false;
      content.style.transition = "none";
    }, { passive: true });

    content.addEventListener("touchmove", (e) => {
      if (!isTracking || e.touches.length !== 1) return;
      currentX = e.touches[0].clientX;
      const currentY = e.touches[0].clientY;
      const dx = currentX - startX;
      const dy = currentY - startY;

      if (!isHorizontal) {
        if (Math.abs(dx) > 7 && Math.abs(dx) > Math.abs(dy)) {
          isHorizontal = true;
        } else if (Math.abs(dy) > 7) {
          isTracking = false;
          return;
        }
      }

      if (isHorizontal) {
        if (e.cancelable) e.preventDefault();
        const baseOffset = isOpen ? -80 : 0;
        let targetX = baseOffset + dx;
        if (targetX > 0) targetX = 0;
        if (targetX < -130) targetX = -130 - (targetX + 130) * 0.2;
        content.style.transform = `translateX(${targetX}px)`;
      }
    }, { passive: false });

    const handleTouchEnd = () => {
      if (!isTracking) return;
      isTracking = false;
      if (!isHorizontal) return;

      const dx = currentX - startX;
      const baseOffset = isOpen ? -80 : 0;
      const effectiveOffset = baseOffset + dx;

      if (effectiveOffset < -85) {
        executeRemovalWithAnimation();
      } else if (effectiveOffset < -35) {
        snapTo(-80);
      } else {
        snapTo(0);
      }
    };

    content.addEventListener("touchend", handleTouchEnd, { passive: true });
    content.addEventListener("touchcancel", handleTouchEnd, { passive: true });

    // Desktop mouse dragging support
    content.addEventListener("mousedown", (e) => {
      if (e.button !== 0) return;
      let mouseStartX = e.clientX;
      let mouseCurrentX = mouseStartX;
      let isDraggingMouse = true;
      content.style.transition = "none";

      const onMouseMove = (moveEvt) => {
        if (!isDraggingMouse) return;
        mouseCurrentX = moveEvt.clientX;
        const dx = mouseCurrentX - mouseStartX;
        const baseOffset = isOpen ? -80 : 0;
        let targetX = baseOffset + dx;
        if (targetX > 0) targetX = 0;
        if (targetX < -130) targetX = -130;
        content.style.transform = `translateX(${targetX}px)`;
      };

      const onMouseUp = () => {
        if (!isDraggingMouse) return;
        isDraggingMouse = false;
        window.removeEventListener("mousemove", onMouseMove);
        window.removeEventListener("mouseup", onMouseUp);

        const dx = mouseCurrentX - mouseStartX;
        const baseOffset = isOpen ? -80 : 0;
        const effectiveOffset = baseOffset + dx;

        if (effectiveOffset < -85) {
          executeRemovalWithAnimation();
        } else if (effectiveOffset < -35) {
          snapTo(-80);
        } else {
          snapTo(0);
        }
      };

      window.addEventListener("mousemove", onMouseMove);
      window.addEventListener("mouseup", onMouseUp);
    });
  };

  // Wire menu dish rows
  const dishesContainer = cart.querySelector("#cart-selected-dishes-list");
  if (dishesContainer) {
    dishesContainer.querySelectorAll(".cart-dish-row-wrapper:not(.cart-addon-row-wrapper)").forEach((wrapper) => {
      const itemId = wrapper.dataset.menuId;
      attachSwipeRow(wrapper, () => {
        const idx = d.menuSelections.findIndex((m) => String(m.menu_item_id) === String(itemId));
        if (idx !== -1) {
          d.menuSelections.splice(idx, 1);
        }
        const dishCard = document.querySelector(`.select-card[data-item-id="${itemId}"]`);
        if (dishCard) {
          dishCard.classList.remove("selected");
          const badge = dishCard.querySelector(".item-check-badge");
          if (badge) badge.innerHTML = icon("plus");
        }
        if (typeof window._updateStep3Counts === "function") {
          window._updateStep3Counts();
        }
        const wizNext = document.getElementById("wiz-next");
        if (wizNext && wizard.step === 3) {
          wizNext.textContent = window.innerWidth < 640
            ? `Next: Add-ons (${d.menuSelections.length})`
            : `Next Step: Event Add-ons (${d.menuSelections.length} Chosen)`;
        }
        renderCart();
      });
    });
  }

  // Wire add-on rows
  const addonsContainer = cart.querySelector("#cart-selected-addons-list");
  if (addonsContainer) {
    addonsContainer.querySelectorAll(".cart-addon-row-wrapper").forEach((wrapper) => {
      const addonIdx = Number(wrapper.dataset.addonIdx);
      attachSwipeRow(wrapper, () => {
        if (addonIdx >= 0 && addonIdx < d.additionalCharges.length) {
          d.additionalCharges.splice(addonIdx, 1);
        }
        if (typeof window._updateStep4Addons === "function") {
          window._updateStep4Addons();
        }
        renderCart();
      });
    });
  }
}

function renderCart() {
  const d = wizard.draft;
  const cart = document.getElementById("wizard-cart");
  if (!cart) return;

  const selectedCount = d.menuSelections.length;

  let selectedDishesHtml = "";
  if (d.flowType === "food_set") {
    const sets = d.setSelections || [];
    const setDishes = [];
    sets.forEach((s) => {
      (s.dishes || []).forEach((dd) => {
        setDishes.push({ name: dd.name, category: `${s.name} · Included`, price: 0, removable: false });
      });
    });
    const repDishes = (d.menuSelections || []).map((m, idx) => ({
      name: m.item_name,
      category: m.is_replacement ? "Set Replacement · Included" : (m.category || "Add-on"),
      price: m.price || 0,
      removable: true,
      menu_item_id: m.menu_item_id,
      index: idx,
    }));
    const totalCount = setDishes.length + repDishes.length;
    if (totalCount > 0) {
      selectedDishesHtml = `
        <div class="cart-section-header" style="display:flex; justify-content:space-between; align-items:center; margin:10px 0 8px;">
          <span class="cart-section-title" style="font-size:12px; font-weight:800; text-transform:uppercase; letter-spacing:0.6px; color:var(--text-muted);">Food Set Menu</span>
          <span class="cart-section-badge">${totalCount} DISHES</span>
        </div>
        <div class="cart-selected-dishes-container" id="cart-selected-dishes-list">
          ${setDishes.map((sd) => `
            <div class="cart-dish-row-wrapper" style="pointer-events:none;">
              <div class="cart-dish-row-content">
                <div class="cart-dish-text-col">
                  <div class="cart-dish-name">${escapeHtml(sd.name)}</div>
                  <div class="cart-dish-category" style="color:var(--success); font-weight:700;">${escapeHtml(sd.category)}</div>
                </div>
                <div class="cart-dish-price-col">
                  <span class="cart-dish-included">Included</span>
                </div>
              </div>
            </div>
          `).join("")}
          ${repDishes.map((m) => `
            <div class="cart-dish-row-wrapper" data-menu-id="${m.menu_item_id}" data-index="${m.index}">
              <div class="cart-dish-reveal-action" data-remove-id="${m.menu_item_id}" role="button" aria-label="Remove ${escapeHtml(m.name)}">
                <span>REMOVE</span>
              </div>
              <div class="cart-dish-row-content">
                <div class="cart-dish-text-col">
                  <div class="cart-dish-name">${escapeHtml(m.name)}</div>
                  <div class="cart-dish-category" style="color:var(--gold); font-weight:700;">${escapeHtml(m.category)}</div>
                </div>
                <div class="cart-dish-price-col">
                  ${m.price ? `<span class="cart-dish-price">+ ${peso(m.price)}</span>` : `<span class="cart-dish-included" style="color:var(--gold);">Included</span>`}
                </div>
              </div>
            </div>
          `).join("")}
        </div>
      `;
    } else {
      selectedDishesHtml = `
        <div class="cart-section-header" style="display:flex; justify-content:space-between; align-items:center; margin:10px 0 8px;">
          <span class="cart-section-title" style="font-size:12px; font-weight:800; text-transform:uppercase; letter-spacing:0.6px; color:var(--text-muted);">Food Set Menu</span>
          <span class="cart-section-badge" style="background:var(--border) !important; color:var(--text-muted) !important;">0 SELECTED</span>
        </div>
        <div class="cart-empty-dishes">
          No food set selected yet. Tap a food set card to select.
        </div>
      `;
    }
  } else if (selectedCount > 0) {
    selectedDishesHtml = `
      <div class="cart-section-header" style="display:flex; justify-content:space-between; align-items:center; margin:10px 0 8px;">
        <span class="cart-section-title" style="font-size:12px; font-weight:800; text-transform:uppercase; letter-spacing:0.6px; color:var(--text-muted);">Selected Menu</span>
        <span class="cart-section-badge">${selectedCount} SELECTED</span>
      </div>
      <div class="cart-selected-dishes-container" id="cart-selected-dishes-list">
        ${d.menuSelections.map((m, idx) => `
          <div class="cart-dish-row-wrapper" data-menu-id="${m.menu_item_id}" data-index="${idx}">
            <div class="cart-dish-reveal-action" data-remove-id="${m.menu_item_id}" role="button" aria-label="Remove ${escapeHtml(m.item_name)}">
              <span>REMOVE</span>
            </div>
            <div class="cart-dish-row-content">
              <div class="cart-dish-text-col">
                <div class="cart-dish-name">${escapeHtml(m.item_name)}</div>
                <div class="cart-dish-category">${escapeHtml(m.category || "Menu Item")}</div>
              </div>
              <div class="cart-dish-price-col">
                ${m.price ? `<span class="cart-dish-price">+ ${peso(m.price)}</span>` : `<span class="cart-dish-included">Included</span>`}
              </div>
            </div>
          </div>
        `).join("")}
      </div>
    `;
  } else {
    selectedDishesHtml = `
      <div class="cart-section-header" style="display:flex; justify-content:space-between; align-items:center; margin:10px 0 8px;">
        <span class="cart-section-title" style="font-size:12px; font-weight:800; text-transform:uppercase; letter-spacing:0.6px; color:var(--text-muted);">Selected Menu</span>
        <span class="cart-section-badge" style="background:var(--border) !important; color:var(--text-muted) !important;">0 SELECTED</span>
      </div>
      <div class="cart-empty-dishes">
        No dishes selected yet. Tap a dish to select. Swipe left to remove.
      </div>
    `;
  }

  let addonsHtml = "";
  if (d.additionalCharges && d.additionalCharges.length > 0) {
    addonsHtml = `
      <div class="cart-section-header" style="display:flex; justify-content:space-between; align-items:center; margin:14px 0 8px;">
        <span class="cart-section-title" style="font-size:12px; font-weight:800; text-transform:uppercase; letter-spacing:0.6px; color:var(--text-muted);">Add-ons &amp; Extras</span>
        <span class="cart-section-badge" style="font-size:11px !important; font-weight:800 !important; padding:2px 8px !important; border-radius:9999px !important; background:var(--gold) !important; color:#000 !important;">${d.additionalCharges.length} ADDED</span>
      </div>
      <div class="cart-selected-dishes-container" id="cart-selected-addons-list">
        ${d.additionalCharges.map((c, idx) => `
          <div class="cart-dish-row-wrapper cart-addon-row-wrapper" data-addon-idx="${idx}">
            <div class="cart-dish-reveal-action" data-remove-addon-idx="${idx}" role="button" aria-label="Remove ${escapeHtml(c.description)}">
              <span>REMOVE</span>
            </div>
            <div class="cart-dish-row-content">
              <div class="cart-dish-text-col">
                <div class="cart-dish-name">${escapeHtml(c.description)}</div>
                <div class="cart-dish-category">EVENT ADD-ON</div>
              </div>
              <div class="cart-dish-price-col">
                <span class="cart-dish-price" style="color:var(--gold); font-weight:700;">${peso(c.amount)}</span>
              </div>
            </div>
          </div>
        `).join("")}
      </div>
    `;
  }

  const total = grandTotal(d);
  const downPct = total > 0 ? Math.round(((d.downPayment || 0) / total) * 100) : 0;

  cart.innerHTML = `
    <h3 style="font-size:16px; margin:0 0 14px; display:flex; align-items:center; gap:8px;">
      ${icon("shoppingBag")} Live Event Summary
    </h3>
    <div style="border-bottom:1.5px solid var(--border); padding-bottom:10px; margin-bottom:10px;">
      <div style="display:flex; justify-content:space-between; font-size:14px; margin-bottom:6px;">
        <span style="color:var(--text-muted);">${d.flowType === "food_set" ? "Food Sets" : d.flowType === "food_tray" ? "Order Type" : d.flowType === "food_service" ? "Food & Services" : "Package"}</span>
        <span style="font-weight:700; color:var(--text);">${
          d.flowType === "food_set"
            ? escapeHtml((d.setSelections || []).map((s) => `${s.name} x${s.quantity}`).join(", ") || "None")
            : d.flowType === "food_tray"
              ? "Food Tray"
              : d.flowType === "food_service"
                ? escapeHtml(d.package.name || "Food & Services Package")
                : escapeHtml(d.package.name || "None")
        }</span>
      </div>
      <div style="display:flex; justify-content:space-between; font-size:14px;">
        <span style="color:var(--text-muted);">${d.flowType === "food_set" ? "No. of Sets" : isFoodSet(d.package.name) ? "No. of Sets" : "No. of Pax"}</span>
        <span style="font-weight:700; color:var(--gold);">${d.flowType === "food_set" ? setSelectionsTotalQty(d) : (d.event.pax || 0)} ${d.flowType === "food_set" || isFoodSet(d.package.name) ? "set(s)" : "pax"}</span>
      </div>
    </div>
    
    <div style="border-bottom:1.5px solid var(--border); padding-bottom:10px; margin-bottom:10px;">
      ${selectedDishesHtml}
      ${addonsHtml}
    </div>

    <div style="display:flex; justify-content:space-between; align-items:baseline; margin-top:12px;">
      <span style="font-size:15px; font-weight:700;">Grand Total</span>
      <span style="font-family:'Outfit',sans-serif; font-size:24px; font-weight:800; color:var(--gold);">${peso(total)}</span>
    </div>
    <div style="color:var(--text-muted); font-size:12px; margin-top:4px;">
      Down payment: <b style="color:var(--text);">${peso(d.downPayment)}</b> (${downPct}%)
    </div>
    ${wizard.step < 6 ? `
      <button class="btn btn-primary btn-block" id="cart-quick-next" style="margin-top:14px; font-weight:800; padding:12px; font-size:14px; box-shadow:0 4px 14px var(--accent-glow);">
        Next Step ${icon("arrowRight")}
      </button>
    ` : ""}
    <button class="btn btn-ghost btn-block" id="cancel-order" style="margin-top:10px; font-size:12.5px;">
      ${icon("trash")} Discard Order
    </button>
  `;

  wireCartSwipeToRemove(cart);

  cart.querySelector("#cart-quick-next")?.addEventListener("click", () => {
    // Forward to the current step's primary next button so all form inputs are properly harvested into state and validated!
    const stepNextBtn = document.getElementById("wiz-next") || document.getElementById("sticky-next-btn-top");
    if (stepNextBtn) {
      stepNextBtn.click();
      return;
    }
    if (wizard.step < 6) {
      wizard.step++;
      render();
    }
  });
  cart.querySelector("#cancel-order").addEventListener("click", confirmCancelOrder);
}

function stepCard() {
  return document.getElementById("wizard-step-card");
}

function stepBody() {
  return document.getElementById("wizard-step-body");
}

function stepFooter() {
  return document.getElementById("wizard-step-footer");
}

function footer(nextLabel, onNext, backEnabled = true) {
  const footerEl = stepFooter();
  if (footerEl) {
    footerEl.innerHTML = `
      <button class="btn btn-secondary" id="wiz-back" ${backEnabled ? "" : "disabled"}>
        ${icon("arrowLeft")} Back
      </button>
      <button class="btn btn-primary" id="wiz-next">
        ${nextLabel} ${icon("arrowRight")}
      </button>
    `;
    footerEl.querySelector("#wiz-back").addEventListener("click", () => {
      if (wizard.step > 1) { wizard.step--; render(); }
    });
    footerEl.querySelector("#wiz-next").addEventListener("click", onNext);
  } else {
    const card = stepCard();
    if (!card) return;
    const wrap = document.createElement("div");
    wrap.className = "wizard-step-footer";
    wrap.innerHTML = `
      <button class="btn btn-secondary" id="wiz-back" ${backEnabled ? "" : "disabled"}>
        ${icon("arrowLeft")} Back
      </button>
      <button class="btn btn-primary" id="wiz-next">
        ${nextLabel} ${icon("arrowRight")}
      </button>
    `;
    card.appendChild(wrap);
    wrap.querySelector("#wiz-back").addEventListener("click", () => {
      if (wizard.step > 1) { wizard.step--; render(); }
    });
    wrap.querySelector("#wiz-next").addEventListener("click", onNext);
  }
}

async function renderStep() {
  const target = stepBody() || stepCard();
  switch (wizard.step) {
    case 1: return renderStepCustomer(target);
    case 2: return renderStepPackage(target);
    case 3: return renderStepMenu(target);
    case 4: return renderStepAddons(target);
    case 5: return renderStepBilling(target);
    case 6: return renderStepPreview(target);
    case 7: return renderStepTerms(target);
    case 8: return renderStepSurvey(target);
  }
}

// ── Step 1: Customer ─────────────────────────────────────────────────

function renderStepCustomer(card) {
  const d = wizard.draft;
  card.innerHTML = `
    <h2 style="margin:0 0 8px; display:flex; align-items:center; gap:10px;">
      ${icon("user")} Customer Information
    </h2>
    <p style="color:var(--text-muted); margin:0 0 20px; font-size:14px;">
      Enter the customer's contact details or look up an existing record.
    </p>

    <div style="display:flex; gap:10px; margin-bottom:20px;">
      <button class="btn btn-secondary" id="tab-new" style="flex:1;">
        ${icon("plus")} New Customer
      </button>
      <button class="btn btn-secondary" id="tab-search" style="flex:1;">
        ${icon("search")} Search Directory
      </button>
    </div>
    <div id="customer-panel"></div>
  `;
  const panel = card.querySelector("#customer-panel");

  function proceedToStep2() {
    if (!d.customer.id) {
      d.customer.name = (panel.querySelector("#c-name")?.value || "").trim();
      d.customer.contact = panel.querySelector("#c-contact")?.value || "";
      d.customer.email = panel.querySelector("#c-email")?.value || "";
      d.customer.street = (panel.querySelector("#c-street")?.value || "").trim();
      d.customer.cityBrgy = (panel.querySelector("#c-city-brgy")?.value || "").trim();
      d.customer.address = [d.customer.street, d.customer.cityBrgy].filter(Boolean).join(", ");
    }
    if (!d.customer.name) { toast("Customer name is required.", "error"); return; }
    wizard.step = 2;
    render();
  }

  function showNewForm() {
    card.querySelector("#tab-new").className = "btn btn-primary";
    card.querySelector("#tab-search").className = "btn btn-secondary";
    panel.innerHTML = `
      <div class="form-group">
        <label>Full Name *</label>
        <input type="text" class="form-control" id="c-name" placeholder="e.g. Maria Santos" value="${escapeHtml(d.customer.name)}" autofocus>
      </div>
      <div class="grid-2">
        <div class="form-group">
          <label>Contact Phone (11 digits)</label>
          <input type="tel" class="form-control" id="c-contact" placeholder="09xxxxxxxxx" maxlength="11" value="${escapeHtml(d.customer.contact)}">
        </div>
        <div class="form-group">
          <label>Email Address</label>
          <input type="email" class="form-control" id="c-email" placeholder="name@email.com" value="${escapeHtml(d.customer.email)}">
        </div>
      </div>
      <div class="grid-2">
        <div class="form-group">
          <label>Barangay / City (Search)</label>
          <input type="text" class="form-control" id="c-city-brgy" placeholder="Search barangay or city…" value="${escapeHtml(d.customer.cityBrgy || "")}" autocomplete="off">
          <div id="address-results" style="margin-top:8px;"></div>
        </div>
        <div class="form-group">
          <label>Street / House / Bldg / Unit No.</label>
          <input type="text" class="form-control" id="c-street" placeholder="e.g. 123 Katipunan St., Unit 4B" value="${escapeHtml(d.customer.street || "")}">
        </div>
      </div>
    `;

    const nameInput = panel.querySelector("#c-name");
    const contactInput = panel.querySelector("#c-contact");
    const emailInput = panel.querySelector("#c-email");
    const cityBrgyInput = panel.querySelector("#c-city-brgy");
    const streetInput = panel.querySelector("#c-street");
    const addrResults = panel.querySelector("#address-results");

    // Auto-focus first name immediately
    requestAnimationFrame(() => {
      nameInput?.focus();
    });

    // Enter on Name -> focus Contact
    nameInput?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        contactInput?.focus();
      }
    });

    // Contact 11-digit or Enter -> focus Email
    contactInput?.addEventListener("input", () => {
      let val = contactInput.value.replace(/\D/g, "");
      if (val.length > 11) val = val.slice(0, 11);
      contactInput.value = val;
      if (val.length === 11) {
        emailInput?.focus();
      }
    });
    contactInput?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        emailInput?.focus();
      }
    });

    // Enter on Email -> focus City/Brgy
    emailInput?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        cityBrgyInput?.focus();
      }
    });

    // City/Brgy search and selection -> focus Street
    let addrTimer = null;
    cityBrgyInput?.addEventListener("input", () => {
      clearTimeout(addrTimer);
      const q = cityBrgyInput.value;
      addrTimer = setTimeout(async () => {
        if (q.trim().length < 2) { addrResults.innerHTML = ""; return; }
        const results = await api.searchAddress(q);
        addrResults.innerHTML = results.map(
          (r) => `<div class="btn btn-secondary btn-block" style="margin-bottom:6px; text-align:left; justify-content:flex-start; font-size:13px;" data-addr="${escapeHtml(r.display_text)}">${icon("search")} ${escapeHtml(r.display_text)}</div>`
        ).join("");
        addrResults.querySelectorAll("[data-addr]").forEach((el) => {
          el.addEventListener("click", () => {
            cityBrgyInput.value = el.dataset.addr;
            addrResults.innerHTML = "";
            streetInput?.focus();
          });
        });
      }, 250);
    });
    cityBrgyInput?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        streetInput?.focus();
      }
    });

    // Enter on Street -> Auto-next to Step 2 (Event & Package)
    streetInput?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        proceedToStep2();
      }
    });
  }

  function showSearchForm() {
    card.querySelector("#tab-new").className = "btn btn-secondary";
    card.querySelector("#tab-search").className = "btn btn-primary";
    panel.innerHTML = `
      <div class="form-group">
        <label>Search Existing Records</label>
        <input type="text" class="form-control" id="c-search" placeholder="Type customer name or contact number…" autofocus>
      </div>
      <div id="search-results"></div>
      ${d.customer.id ? `
        <div class="card card-elevated" style="margin-top:14px; display:flex; justify-content:space-between; align-items:center;">
          <div>
            <div style="font-size:12px; color:var(--success); font-weight:700;">${icon("checkCircle")} SELECTED CUSTOMER</div>
            <div style="font-size:16px; font-weight:700;">${escapeHtml(d.customer.name)}</div>
            <div style="font-size:13px; color:var(--text-muted);">${escapeHtml(d.customer.contact)} · ${escapeHtml(d.customer.address)}</div>
          </div>
          <button class="btn btn-ghost" id="clear-selected">${icon("close")} Change</button>
        </div>
      ` : ""}
    `;

    const searchInput = panel.querySelector("#c-search");
    const resultsEl = panel.querySelector("#search-results");

    requestAnimationFrame(() => {
      searchInput?.focus();
    });

    if (d.customer.id) {
      panel.querySelector("#clear-selected").addEventListener("click", () => {
        d.customer = { id: null, name: "", contact: "", email: "", address: "" };
        showSearchForm();
      });
    }

    const renderSearchResults = async (query = "") => {
      const results = await api.searchCustomers(query);
      if (!results || results.length === 0) {
        resultsEl.innerHTML = `<p style="color:var(--text-muted); padding:10px;">No matching customers found.</p>`;
        return;
      }
      resultsEl.innerHTML = results.map((r) => `
        <div class="card card-elevated customer-search-item" style="margin-bottom:8px; cursor:pointer; transition:transform 0.2s; padding:12px 14px;" data-id="${r.id}">
          <b style="color:var(--text); font-size:15px;">${escapeHtml(r.name)}</b><br>
          <span style="color:var(--text-muted); font-size:13px;">${escapeHtml(r.contact || "No contact")} · ${escapeHtml(r.address || "Cebu")}</span>
        </div>
      `).join("");
      
      // Auto-next to Event & Package upon selecting existing customer record
      resultsEl.querySelectorAll(".customer-search-item").forEach((el) => {
        el.addEventListener("click", () => {
          const found = results.find((r) => String(r.id) === el.dataset.id);
          if (found) {
            d.customer = { id: found.id, name: found.name, contact: found.contact, email: found.email, address: found.address };
            toast(`Selected customer: ${found.name}`, "success");
            wizard.step = 2;
            render();
          }
        });
      });
    };

    // Populate existing customers immediately so list is visible right away!
    renderSearchResults("");

    let timer = null;
    searchInput?.addEventListener("input", () => {
      clearTimeout(timer);
      timer = setTimeout(() => {
        renderSearchResults(searchInput.value);
      }, 200);
    });
  }

  card.querySelector("#tab-new").addEventListener("click", showNewForm);
  card.querySelector("#tab-search").addEventListener("click", showSearchForm);
  showNewForm();

  footer("Next Step", proceedToStep2, false);
}

// ── Food Set picker (Order Type = "food_set") ────────────────────────
// Renders one card per predefined Food Set (Set A-E, pkg_is_set=1) with a
// quantity stepper (supports picking the same set multiple times or mixing
// different sets) and a "Customize Dishes" button.

function findSetSelection(d, setId) {
  return (d.setSelections || []).find((s) => Number(s.set_id) === Number(setId));
}

function renderFoodSetCards(d) {
  if (!foodSetsCache.length) {
    return `<p style="color:var(--text-muted); font-style:italic; padding:20px;">No predefined Food Sets found. Ask the owner to mark packages as "Food Set" in the Menu section.</p>`;
  }
  const totalSets = setSelectionsTotalQty(d);
  const targetSets = Math.max(1, Number(d.event.numSets || 1));
  const canAddMore = totalSets < targetSets;

  return `
    <div class="fs-tracker-card" style="display:flex; justify-content:space-between; align-items:center; background:rgba(255,255,255,0.04); border:1.5px solid ${totalSets === targetSets ? 'var(--success,#10B981)' : 'var(--primary,#2563EB)'}; border-radius:10px; padding:12px 16px; margin-bottom:14px;">
      <div>
        <span style="font-size:11px; text-transform:uppercase; letter-spacing:0.5px; font-weight:700; color:var(--text-muted); display:block;">Selection Progress</span>
        <span style="font-size:15px; font-weight:800; color:var(--text);">Selected ${totalSets} of ${targetSets} sets</span>
      </div>
      <div style="font-size:13px; font-weight:700;">
        ${totalSets === targetSets ? '<span style="color:var(--success,#10B981); font-weight:800;">✓ Target Reached</span>' : (totalSets < targetSets ? `<span style="color:var(--gold,#F59E0B); font-weight:800;">${targetSets - totalSets} more set(s) needed</span>` : `<span style="color:var(--danger,#EF4444); font-weight:800;">${totalSets - targetSets} over target</span>`)}
      </div>
    </div>
    <div class="kiosk-grid" id="food-sets-grid">
      ${foodSetsCache.map((set) => {
        const sel = findSetSelection(d, set.id);
        const qty = sel ? sel.quantity : 0;
        const dishes = (sel && sel.dishes && sel.dishes.length) ? sel.dishes : (set.dishes || []);
        const removedCount = sel && sel.removedDishes ? sel.removedDishes.length : 0;
        return `
        <div class="kiosk-food-card select-card food-set-card ${qty > 0 ? "selected" : ""}" data-set-id="${set.id}" style="cursor:pointer; position:relative; user-select:none;">
          <div class="kiosk-card-body">
            <div style="display:flex; justify-content:space-between; align-items:flex-start; gap:8px;">
              <h4 class="kiosk-card-title">${escapeHtml(set.name)}</h4>
              <div class="kiosk-card-badge item-check-badge" style="position:static; margin:0; flex-shrink:0;">
                ${qty > 0 ? icon("checkCircle") : icon("plus")}
              </div>
            </div>
            <p class="kiosk-card-desc">${escapeHtml(set.description || `Min: ${set.min_pax || 20} pax`)}</p>
            ${(set.inclusions && set.inclusions.length > 0) ? `
              <div style="font-size:11.5px; color:var(--text-muted); margin:6px 0 10px; line-height:1.4;">
                <b style="color:var(--text);">Inclusions:</b> ${set.inclusions.map((x) => escapeHtml(x.label || x.pinc_label || x)).join(" • ")}
              </div>
            ` : ""}
            ${removedCount > 0 ? `
              <div style="font-size:11.5px; color:var(--gold); font-weight:700; margin:4px 0 8px;">
                🔄 ${removedCount} dish(es) removed (to replace in Menu tab)
              </div>
            ` : ""}
            <div class="kiosk-card-footer" style="flex-wrap:wrap; gap:8px;">
              <span class="kiosk-price-tag">${peso(set.price_per_pax)}<span style="font-size:12px; font-weight:600; color:var(--text-muted);"> / set</span></span>
              <div style="display:flex; align-items:center; gap:6px;">
                <button type="button" class="btn btn-secondary btn-fs-qty-minus" data-set-id="${set.id}" ${qty <= 0 ? 'disabled style="opacity:0.4; cursor:not-allowed; width:32px; height:32px; padding:0;"' : 'style="width:32px; height:32px; padding:0;"'} title="Decrease quantity">−</button>
                <span class="btn-fs-qty-val" data-set-id="${set.id}" style="min-width:28px; text-align:center; font-weight:800;">${qty}</span>
                <button type="button" class="btn btn-secondary btn-fs-qty-plus" data-set-id="${set.id}" ${canAddMore ? 'style="width:32px; height:32px; padding:0;"' : 'disabled style="opacity:0.4; cursor:not-allowed; width:32px; height:32px; padding:0;"'} title="${canAddMore ? 'Increase quantity' : `Target limit of ${targetSets} reached`} ">+</button>
              </div>
            </div>
            <div style="display:flex; gap:8px; margin-top:10px;">
              <button type="button" class="btn ${qty > 0 ? 'btn-outline' : 'btn-secondary'} btn-fs-customize" data-set-id="${set.id}" style="flex:1; font-size:12px; font-weight:700;">
                ${icon("utensils")} Customize Dishes
              </button>
              ${qty > 0 ? `
                <button type="button" class="btn btn-ghost btn-fs-unselect" data-set-id="${set.id}" style="font-size:12px; color:var(--danger,#ef4444); font-weight:700; padding:6px 10px;" title="Unselect this food set">
                  Unselect
                </button>
              ` : ""}
            </div>
          </div>
        </div>
      `;
      }).join("")}
    </div>
  `;
}

function updateFsSummary(card, d) {
  const el = card.querySelector("#fs-summary");
  if (!el) return;
  const totalSets = setSelectionsTotalQty(d);
  const targetSets = Math.max(1, Number(d.event.numSets || 1));
  const totalCost = setsTotal(d);
  const totalRemoved = (d.setSelections || []).reduce((sum, s) => sum + (s.removedCount || 0), 0);

  let targetMsg = "";
  if (totalSets === targetSets) {
    targetMsg = `<span style="color:var(--success,#10B981); font-weight:800;">✓ Target met: ${totalSets} / ${targetSets} sets selected</span>`;
  } else if (totalSets < targetSets) {
    targetMsg = `<span style="color:var(--gold,#F59E0B); font-weight:800;">⚠️ Selected ${totalSets} / ${targetSets} sets (${targetSets - totalSets} more needed)</span>`;
  } else {
    targetMsg = `<span style="color:var(--danger,#EF4444); font-weight:800;">⚠️ Selected ${totalSets} / ${targetSets} sets (${totalSets - targetSets} over target)</span>`;
  }

  el.innerHTML = `${targetMsg} — Base Total: <b>${peso(totalCost)}</b>${totalRemoved > 0 ? ` <span style="color:var(--gold); margin-left:8px;">(🔄 ${totalRemoved} dish replacement${totalRemoved > 1 ? "es" : ""} required in Menu tab)</span>` : ""}`;
}

function upsertSetSelection(d, set, quantity) {
  d.setSelections = d.setSelections || [];
  let sel = findSetSelection(d, set.id);
  if (quantity <= 0) {
    d.setSelections = d.setSelections.filter((s) => Number(s.set_id) !== Number(set.id));
    return;
  }
  if (!sel) {
    const origDishes = (set.dishes || []).map((dd) => ({ ...dd }));
    sel = {
      set_id: set.id,
      name: set.name,
      quantity: 0,
      unit_price: Number(set.price_per_pax) || 0,
      originalDishes: origDishes,
      dishes: origDishes.map((dd) => ({ ...dd })),
      removedDishes: [],
      removedCount: 0,
    };
    d.setSelections.push(sel);
  }
  sel.quantity = quantity;
}

function wireFoodSetCards(card, d) {
  const listEl = card.querySelector("#food-sets-list");
  if (!listEl) return;

  function refreshList() {
    listEl.innerHTML = renderFoodSetCards(d);
    attachListeners();
    updateFsSummary(card, d);
    renderCart();
  }

  function handleAddSet(setId) {
    const set = foodSetsCache.find((s) => Number(s.id) === Number(setId));
    if (!set) return;
    const total = setSelectionsTotalQty(d);
    const target = Math.max(1, Number(d.event.numSets || 1));
    if (total >= target) {
      toast(`Target limit of ${target} set(s) reached. Increase No. of Sets to add more.`, "info");
      return;
    }
    const sel = findSetSelection(d, setId);
    const curQty = sel ? sel.quantity : 0;
    upsertSetSelection(d, set, curQty + 1);
    toast(curQty === 0 ? `Selected ${set.name}` : `Added +1 ${set.name}`, "success");
    refreshList();
  }

  function handleRemoveSet(setId, decrementOnly = false) {
    const set = foodSetsCache.find((s) => Number(s.id) === Number(setId));
    if (!set) return;
    const sel = findSetSelection(d, setId);
    if (!sel || sel.quantity <= 0) return;
    const newQty = decrementOnly ? Math.max(0, sel.quantity - 1) : 0;
    upsertSetSelection(d, set, newQty);
    toast(newQty > 0 ? `Decreased ${set.name}` : `Unselected ${set.name}`, "info");

    refreshList();
  }

  function attachListeners() {
    // Stepper Minus button
    listEl.querySelectorAll(".btn-fs-qty-minus").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        e.preventDefault();
        handleRemoveSet(btn.dataset.setId, true);
      });
    });

    // Stepper Plus button
    listEl.querySelectorAll(".btn-fs-qty-plus").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        e.preventDefault();
        handleAddSet(btn.dataset.setId);
      });
    });

    // Unselect button
    listEl.querySelectorAll(".btn-fs-unselect").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        e.preventDefault();
        handleRemoveSet(btn.dataset.setId, false);
      });
    });

    // Customize Dishes button
    listEl.querySelectorAll(".btn-fs-customize").forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        e.preventDefault();
        const setId = Number(btn.dataset.setId);
        const set = foodSetsCache.find((s) => Number(s.id) === setId);
        if (!set) return;
        let sel = findSetSelection(d, setId);
        if (!sel || sel.quantity <= 0) {
          const total = setSelectionsTotalQty(d);
          const target = Math.max(1, Number(d.event.numSets || 1));
          if (total >= target) {
            toast(`Target limit of ${target} set(s) reached. Increase No. of Sets to add more.`, "info");
            return;
          }
          upsertSetSelection(d, set, 1);
          sel = findSetSelection(d, setId);
        }
        btn.disabled = true;
        try {
          await openFoodSetCustomizeModal(set, sel, card, () => refreshList());
        } finally {
          btn.disabled = false;
        }
      });
    });

    // Card click toggles selection
    listEl.querySelectorAll(".food-set-card").forEach((cardEl) => {
      cardEl.addEventListener("click", (e) => {
        if (e.target.closest("button") || e.target.closest(".btn-fs-customize") || e.target.closest(".btn-fs-unselect")) {
          return;
        }
        const setId = Number(cardEl.dataset.setId);
        const sel = findSetSelection(d, setId);
        if (sel && sel.quantity > 0) {
          handleRemoveSet(setId, false);
        } else {
          handleAddSet(setId);
        }
      });
    });
  }

  attachListeners();
  updateFsSummary(card, d);
}

async function openFoodSetCustomizeModal(set, sel, cardContext, onSaved) {
  const modalId = "fs-customize-modal";
  // Ensure dishes are loaded for this set
  if (!set.dishes || !set.dishes.length) {
    try {
      const items = await api.getPackageItems(set.id);
      if (items && items.length) {
        set.dishes = items.map((it) => ({
          name: it.item_name || it.name,
          category: it.category || "Main Dish",
          price: Number(it.price || 0),
          quantity: 1,
        }));
      }
    } catch (_) {}
  }

  // Fallback if still empty: parse from description
  if ((!set.dishes || !set.dishes.length) && set.description && set.description.includes("(") && set.description.includes(")")) {
    const match = set.description.match(/\((.*?)\)/);
    if (match && match[1]) {
      set.dishes = match[1].split(",").map((s) => s.trim()).filter(Boolean).map((n) => ({
        name: n,
        category: "Main Dish",
        price: 0,
        quantity: 1,
      }));
    }
  }

  if (!sel.originalDishes || !sel.originalDishes.length) {
    sel.originalDishes = (set.dishes || []).map((dd) => ({ ...dd }));
  }
  if (!sel.dishes || !sel.dishes.length) {
    sel.dishes = (sel.originalDishes || []).map((dd) => ({ ...dd }));
  }
  if (!sel.removedDishes) {
    sel.removedDishes = [];
  }

  let keptDishes = sel.dishes.map((dd) => ({ ...dd }));
  let removedDishes = sel.removedDishes.map((dd) => ({ ...dd }));
  const originalList = sel.originalDishes.length ? sel.originalDishes : (set.dishes || []);

  function buildModalBodyHtml() {
    const remCount = removedDishes.length;
    return `
      <p style="color:var(--text-muted); font-size:13px; margin:0 0 14px; line-height:1.5;">
        Customize the dishes for <b>${escapeHtml(set.name)}</b>. If you remove any dish, you will be expected to select an <b>exact 1-for-1 replacement</b> in the next Menu Selection tab.
      </p>

      <div style="margin-bottom:14px;">
        ${remCount > 0 ? `
          <div style="background:rgba(234,179,8,0.12); border:1.5px solid rgba(234,179,8,0.4); border-radius:10px; padding:12px 14px; font-size:13px; color:var(--gold); font-weight:700; display:flex; align-items:center; gap:8px;">
            ${icon("refresh")} <span><b>${remCount} dish(es) removed</b> — Expecting <b>${remCount} replacement dish(es)</b> in the next Menu Selection tab.</span>
          </div>
        ` : `
          <div style="background:rgba(16,185,129,0.1); border:1.5px solid rgba(16,185,129,0.3); border-radius:10px; padding:12px 14px; font-size:13px; color:var(--success); font-weight:600; display:flex; align-items:center; gap:8px;">
            ${icon("checkCircle")} <span>All standard dishes included. (0 replacements needed).</span>
          </div>
        `}
      </div>

      <div id="fs-dish-rows" style="display:flex; flex-direction:column; gap:10px; max-height:360px; overflow-y:auto; padding-right:4px;">
        ${originalList.map((origDish) => {
          const isKept = keptDishes.some((k) => k.name.toLowerCase() === origDish.name.toLowerCase());
          return `
            <div style="display:flex; justify-content:space-between; align-items:center; gap:12px; border:1.5px solid ${isKept ? 'var(--border)' : 'rgba(239,68,68,0.4)'}; background:${isKept ? 'var(--card-bg)' : 'rgba(239,68,68,0.06)'}; border-radius:10px; padding:10px 14px;">
              <div style="flex:1;">
                <div style="font-weight:700; font-size:14px; ${isKept ? '' : 'text-decoration:line-through; opacity:0.75; color:var(--danger,#ef4444);'}">
                  ${escapeHtml(origDish.name)}
                </div>
                <div style="font-size:11.5px; color:var(--text-muted); margin-top:2px;">
                  ${escapeHtml(origDish.category || "Main Dish")} · 
                  <span style="font-weight:700; color:${isKept ? 'var(--success)' : 'var(--danger,#ef4444)'};">
                    ${isKept ? "✓ Included in Set" : "✕ Removed (Needs 1 Replacement)"}
                  </span>
                </div>
              </div>
              <div>
                ${isKept ? `
                  <button type="button" class="btn btn-outline fs-dish-remove-btn" data-dish-name="${escapeHtml(origDish.name)}" style="color:var(--danger,#ef4444); border-color:var(--danger,#ef4444); font-size:12px; padding:6px 12px; font-weight:700; display:inline-flex; align-items:center; gap:6px;">
                    ${icon("trash")} Remove Dish
                  </button>
                ` : `
                  <button type="button" class="btn btn-secondary fs-dish-restore-btn" data-dish-name="${escapeHtml(origDish.name)}" style="font-size:12px; padding:6px 12px; font-weight:700; display:inline-flex; align-items:center; gap:6px;">
                    ${icon("refresh")} Restore Dish
                  </button>
                `}
              </div>
            </div>
          `;
        }).join("")}
      </div>
    `;
  }

  function rebindModalHandlers(modalEl) {
    modalEl.querySelectorAll(".fs-dish-remove-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const dName = btn.dataset.dishName;
        const idx = keptDishes.findIndex((k) => k.name.toLowerCase() === dName.toLowerCase());
        if (idx !== -1) {
          const removed = keptDishes.splice(idx, 1)[0];
          removedDishes.push(removed);
          updateModalView(modalEl);
        }
      });
    });

    modalEl.querySelectorAll(".fs-dish-restore-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const dName = btn.dataset.dishName;
        const idx = removedDishes.findIndex((r) => r.name.toLowerCase() === dName.toLowerCase());
        if (idx !== -1) {
          const restored = removedDishes.splice(idx, 1)[0];
          keptDishes.push(restored);
          updateModalView(modalEl);
        }
      });
    });
  }

  function updateModalView(modalEl) {
    const bodyContainer = modalEl.querySelector(".modal-body") || modalEl;
    bodyContainer.innerHTML = buildModalBodyHtml();
    rebindModalHandlers(modalEl);
  }

  openModal({
    id: modalId,
    title: `${icon("utensils")} Customize ${escapeHtml(set.name)} Dishes`,
    bodyHtml: buildModalBodyHtml(),
    footerHtml: `
      <button class="btn btn-secondary" data-close>Cancel</button>
      <button class="btn btn-outline" id="btn-fs-save-dishes">${icon("check")} Save Changes</button>
      <button class="btn btn-primary" id="btn-fs-save-and-proceed" style="font-weight:800; display:inline-flex; align-items:center; gap:6px;">
        Save &amp; Go to Menu Selection ${icon("arrowRight")}
      </button>
    `,
  });

  const modalEl = document.getElementById(modalId);
  rebindModalHandlers(modalEl);

  function applySavedDishes() {
    sel.originalDishes = originalList.map((d) => ({ ...d }));
    sel.dishes = keptDishes.map((d) => ({ ...d }));
    sel.removedDishes = removedDishes.map((d) => ({ ...d }));
    sel.removedCount = removedDishes.length;
    closeModal(modalId);
    if (typeof onSaved === "function") onSaved();
  }

  modalEl.querySelector("#btn-fs-save-dishes")?.addEventListener("click", () => {
    applySavedDishes();
    toast(`Saved customizations for ${set.name}`, "success");
  });

  modalEl.querySelector("#btn-fs-save-and-proceed")?.addEventListener("click", () => {
    applySavedDishes();
    if (wizard.step === 2) {
      const stepNext = document.getElementById("wiz-next") || document.getElementById("sticky-pkg-next-top");
      if (stepNext) {
        stepNext.click();
      } else {
        wizard.step = 3;
        render();
      }
    } else if (wizard.step === 3) {
      render();
    }
  });
}

// ── Step 2: Package & Event ──────────────────────────────────────────

async function renderStepPackage(card) {
  const d = wizard.draft;
  if (!packagesCache.length && !foodSetsCache.length && !foodServicesCache.length) {
    card.innerHTML = `<h2 style="margin:0 0 10px;">${icon("package")} Event &amp; Package</h2><p style="color:var(--text-muted);">Fetching packages from Live Database…</p>`;
    try {
      const [pkgsRaw, occs, setsRaw] = await Promise.all([
        api.getPackages(),
        api.getOccasions().catch(() => []),
        api.getFoodSets().catch(() => [])
      ]);
      const pkgs = await attachPackageInclusions(pkgsRaw);
      const sets = await attachPackageInclusions(setsRaw || []);
    packagesCache = pkgs.filter((p) => !p.is_set && !p.is_food_service);
    foodSetsCache = sets && sets.length ? sets : pkgs.filter((p) => p.is_set);
    foodServicesCache = pkgs.filter((p) => p.is_food_service);
    for (const set of foodSetsCache) {
      if (!set.dishes || !set.dishes.length) {
        try {
          const items = await api.getPackageItems(set.id);
          if (items && items.length) {
            set.dishes = items.map((it) => ({
              name: it.item_name || it.name,
              category: it.category || "Main Dish",
              price: Number(it.price || 0),
              quantity: 1,
            }));
          }
        } catch (_) {}
      }
      if ((!set.dishes || !set.dishes.length) && set.description && set.description.includes("(") && set.description.includes(")")) {
        const match = set.description.match(/\((.*?)\)/);
        if (match && match[1]) {
          set.dishes = match[1].split(",").map((s) => s.trim()).filter(Boolean).map((n) => ({
            name: n,
            category: "Main Dish",
            price: 0,
            quantity: 1,
          }));
        }
      }
    }
    if (occs && occs.length > 0) {
      occasionsCache = occs.map((o) => (typeof o === "string" ? o : o.name));
    }
  } catch (err) {
    card.innerHTML = `
      <div style="padding:36px; text-align:center;">
        <div style="display:inline-flex; align-items:center; justify-content:center; width:56px; height:56px; border-radius:50%; background:rgba(239,68,68,0.15); color:#EF4444; margin-bottom:12px;">${icon("alertCircle")}</div>
        <h3 style="color:#EF4444; margin:0 0 8px;">Live Central Database Disconnected</h3>
        <p style="color:var(--text-muted); max-width:480px; margin:0 auto 20px; font-size:14px; line-height:1.5;">
          Tablet is configured to <b>strictly fetch data only from the Live Central Database</b>. Ensure your laptop is connected to Wi-Fi and the central server is running.
        </p>
        <div style="display:flex; justify-content:center; gap:12px; flex-wrap:wrap;">
          <button class="btn btn-outline" id="setup-live-packages" style="font-weight:700; border:1.5px solid var(--border); padding:10px 20px; display:inline-flex; align-items:center; gap:6px;">${icon("settings")} Setup IP &amp; Credentials</button>
          <button class="btn btn-primary" id="retry-live-packages" style="font-weight:700; padding:10px 20px; display:inline-flex; align-items:center; gap:6px;">${icon("refresh")} Retry Connection</button>
        </div>
      </div>
    `;
    card.querySelector("#setup-live-packages")?.addEventListener("click", () => openLiveDbConfigModal());
    card.querySelector("#retry-live-packages")?.addEventListener("click", () => renderStepPackage(card));
    return;
  }
  }

  // If a package was pre-selected from Quick Options, ensure its full data is synced
  if (d.package.id && packagesCache.length) {
    const pre = packagesCache.find((p) => Number(p.id) === Number(d.package.id));
    if (pre) {
      d.package.name = pre.name;
      d.package.pricePerPax = d.package.pricePerPax || pre.price_per_pax;
      d.package.minPax = pre.min_pax;
      d.package.description = pre.description;
      d.package.image = pre.image;
      if (!d.package.baseTotal) {
        d.package.baseTotal = (d.package.pricePerPax || pre.price_per_pax) * (d.event.pax || 60);
      }
    }
  }

  if (!d.flowType) d.flowType = "package"; // default for existing/quick-option drafts
  if (d.flowType === "food_set") {
    d.event.numSets = d.event.numSets || setSelectionsTotalQty(d) || 1;
    d.event.pax = d.event.numSets || 1;
  }

  const ORDER_TYPES = [
    { key: "package", label: "Packages", desc: "Choose a buffet tier package" },
    { key: "food_tray", label: "Food Tray", desc: "Mix &amp; match menu items only" },
    { key: "food_set", label: "Food Set", desc: "Predefined Sets A–E" },
    { key: "food_service", label: "Food and Services", desc: "Package with added services" },
  ];

  card.innerHTML = `
    <h2 style="margin:0 0 8px; display:flex; align-items:center; gap:10px;">
      ${icon("package")} Event Schedule &amp; Package
    </h2>
    <p style="color:var(--text-muted); margin:0 0 20px; font-size:14px;">
      Fill in your event details and choose a buffet package below.
    </p>

    <div class="form-group" style="margin-bottom:20px;">
      <label>Order Type *</label>
      <div id="order-type-row" style="display:flex; gap:10px; flex-wrap:wrap;">
        ${ORDER_TYPES.map((ot) => `
          <button type="button" class="btn ${d.flowType === ot.key ? "btn-primary" : "btn-secondary"}" data-order-type="${ot.key}" style="flex:1; min-width:150px; padding:12px 14px; text-align:left; display:flex; flex-direction:column; gap:2px;">
            <span style="font-weight:800;">${ot.label}</span>
            <span style="font-size:11px; font-weight:500; opacity:0.85;">${ot.desc}</span>
          </button>
        `).join("")}
      </div>
    </div>

    <div class="grid-2">
      <div class="form-group">
        <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:4px;">
          <label style="margin:0;">Event Date *</label>
          <button type="button" class="btn btn-ghost" id="btn-open-calendar" style="padding:2px 8px; font-size:12px; height:24px; color:var(--accent); font-weight:700; display:inline-flex; align-items:center; gap:4px;">
            ${icon("calendar")} View Calendar
          </button>
        </div>
        <input type="date" class="form-control" id="e-date" value="${d.event.date}">
        <div id="date-conflict-warning" style="display:none; margin-top:6px; padding:6px 10px; border-radius:6px; font-size:12px; font-weight:600; background:rgba(245,158,11,0.15); color:#D97706; border:1px solid rgba(245,158,11,0.3);"></div>
      </div>
      <div class="form-group">
        <label>Event Start &amp; End Time (Optional)</label>
        <div style="display:flex; gap:8px; align-items:center;">
          <input type="time" class="form-control" id="e-time" value="${d.event.time || ''}" placeholder="Start Time" title="Event Start Time" style="flex:1;">
          <span style="color:var(--text-muted); font-size:12px; font-weight:700;">to</span>
          <input type="time" class="form-control" id="e-end-time" value="${d.event.endTime || ''}" placeholder="End Time (Optional)" title="Event End Time (Optional)" style="flex:1;">
        </div>
        <span style="font-size:11px; color:var(--text-muted); margin-top:3px; display:block;">Leave blank if To Be Followed (TBF).</span>
      </div>
    </div>
    <div class="grid-2">
      <div class="form-group">
        <label id="lbl-order-qty">${d.flowType === "food_set" || isFoodSet(d.package.name) ? "No. of Sets (Min: 1 Set) *" : "No. of Pax *"}</label>
        <input type="number" class="form-control" id="e-pax" min="1" max="2000" value="${d.flowType === "food_set" ? (d.event.numSets || setSelectionsTotalQty(d) || 1) : (d.event.pax || 60)}">
        <span id="lbl-order-hint" style="font-size:11px; color:var(--text-muted); margin-top:3px; display:block;">
          ${ d.flowType === "food_set" || isFoodSet(d.package.name) ? "Specify target number of sets, then choose sets below." : "Enter the total number of guests (pax)." }
        </span>
      </div>
      <div class="form-group">
        <label>Occasion / Event Type *</label>
        <select class="form-control" id="e-occasion">
          <option value="">Select Event Occasion…</option>
          ${(() => {
            const list = [...((occasionsCache && occasionsCache.length > 0) ? occasionsCache : OCCASIONS)];
            if (!list.some(x => String(x).trim().toLowerCase() === "food set")) list.unshift("Food Set");
            if (!list.some(x => String(x).trim().toLowerCase() === "food packs")) list.unshift("Food Packs");
            if (!list.some(x => String(x).trim().toLowerCase() === "food and services")) list.unshift("Food and Services");
            const curOcc = (d.event.occasion || (d.flowType === "food_set" ? "Food Set" : d.flowType === "food_service" ? "Food and Services" : "")).toLowerCase();
            return list.map((occ) => `<option value="${escapeHtml(occ)}" ${curOcc === occ.toLowerCase() ? "selected" : ""}>${escapeHtml(occ)}</option>`).join("");
          })()}
        </select>
      </div>
    </div>
    <div class="grid-2" style="grid-template-columns:${d.flowType === "food_set" ? "1fr 1fr" : "1fr 1fr 1fr"};">
      <div class="form-group">
        <label style="display:flex; align-items:center; gap:6px;">
          <input type="checkbox" id="e-pickup-enabled" ${d.event.pickupTime ? "checked" : ""} style="width:auto;"> Pickup Time
        </label>
        <input type="time" class="form-control" id="e-pickup-time" value="${d.event.pickupTime || ''}" ${d.event.pickupTime ? "" : "disabled"}>
      </div>
      <div class="form-group">
        <label style="display:flex; align-items:center; gap:6px;">
          <input type="checkbox" id="e-dropoff-enabled" ${d.event.dropoffTime ? "checked" : ""} style="width:auto;"> Drop-off Time
        </label>
        <input type="time" class="form-control" id="e-dropoff-time" value="${d.event.dropoffTime || ''}" ${d.event.dropoffTime ? "" : "disabled"}>
      </div>
      ${d.flowType !== "food_set" ? `
        <div class="form-group" id="grp-num-sets">
          <label>No. of Sets</label>
          <input type="number" class="form-control" id="e-num-sets" min="0" max="2000" value="${d.event.numSets || 0}">
        </div>
      ` : `<input type="hidden" id="e-num-sets" value="${d.event.numSets || setSelectionsTotalQty(d) || 1}">`}
    </div>
    <div class="grid-2">
      <div class="form-group">
        <label>Venue Barangay / City (Search)</label>
        <input type="text" class="form-control" id="e-venue-city" placeholder="Search barangay or city (or leave blank if TBF)…" value="${escapeHtml(d.event.venueCity || "")}" autocomplete="off">
        <div id="venue-results" style="margin-top:8px;"></div>
      </div>
      <div class="form-group">
        <label>Venue Street / Landmark / Floor / Bldg</label>
        <input type="text" class="form-control" id="e-venue-street" placeholder="e.g. Grand Ballroom, 4th Floor, Skyline Hotel (or To be followed)" value="${escapeHtml(d.event.venueStreet || "")}">
      </div>
    </div>
    <div class="form-group">
      <label style="display:flex; align-items:center; gap:6px;">${icon("palette")} Theme &amp; Motif</label>
      <input type="text" class="form-control" id="e-motif" placeholder="e.g. Rose Gold &amp; Ivory, Black &amp; White Elegance, Garden Green…" value="${escapeHtml(d.event.motif || "")}">
      <span style="font-size:11px; color:var(--text-muted); margin-top:3px; display:block;">Type the event's color theme or motif. This will appear on the official receipt.</span>
    </div>


    <div id="order-type-branch">
      ${d.flowType === "food_set" ? `
        <h3 style="margin:24px 0 8px; font-size:16px;">Choose Food Set(s)</h3>
        <p style="color:var(--text-muted); margin:0 0 14px; font-size:13px;">
          Choose one or more predefined Food Sets below. You can select the same set multiple times
          or mix different sets. Use "Customize Dishes" to change what each set includes.
        </p>
        <div id="food-sets-list">${renderFoodSetCards(d)}</div>
        <div id="fs-summary" style="margin-top:12px; font-weight:700; color:var(--success); font-size:13px;"></div>
      ` : d.flowType === "food_tray" ? `
        <div class="card card-elevated" style="padding:16px; margin:24px 0;">
          <div style="font-weight:700; margin-bottom:4px;">${icon("utensils")} Food Tray — No Package Needed</div>
          <p style="color:var(--text-muted); font-size:13px; margin:0;">
            You'll pick individual dishes directly on the next step (Menu). Set the order's base
            total below (per-tray / manual pricing), then continue to Menu.
          </p>
        </div>
        <div class="grid-2" style="margin-top:12px;">
          <div class="form-group">
            <label id="lbl-price-rate">Price Per Pax (₱)</label>
            <input type="number" class="form-control" id="e-price-per-pax" step="0.01" value="${d.package.pricePerPax || 0}">
          </div>
          <div class="form-group">
            <label>Base Total (₱) — Directly Editable</label>
            <input type="number" class="form-control" id="e-base-total" step="0.01" value="${d.package.baseTotal || 0}">
          </div>
        </div>
      ` : `
        <h3 style="margin:24px 0 12px; font-size:16px;">${d.flowType === "food_service" ? "Select a Food &amp; Services Package" : "Select a Buffet Package"}</h3>
        <div class="kiosk-grid" id="pkg-grid">
          ${((d.flowType === "food_service" ? foodServicesCache : packagesCache) || []).map((p) => {
            const isSelected = Number(d.package.id) === Number(p.id);
            return `
            <div class="kiosk-food-card select-card ${isSelected ? "selected" : ""}" data-id="${p.id}">
              <div class="kiosk-card-img-wrap">
                ${p.image ? `<img src="${p.image}" alt="${escapeHtml(p.name)}" class="kiosk-card-img">` : `
                  <div class="kiosk-card-placeholder">
                    ${icon("package")}
                    <span style="font-size:12px; font-weight:700; opacity:0.85;">${d.flowType === "food_service" ? "Food & Services" : "Buffet Tier"}</span>
                  </div>
                `}
                <div class="kiosk-card-badge">
                  ${isSelected ? icon("checkCircle") : icon("plus")}
                </div>
              </div>
              <div class="kiosk-card-body">
                <div style="display:flex; justify-content:space-between; align-items:flex-start; gap:8px;">
                  <h4 class="kiosk-card-title">${escapeHtml(p.name)}</h4>
                  <button type="button" class="btn btn-ghost btn-view-pkg-details" data-pkg-details="${p.id}" style="padding:4px 8px; font-size:11px; height:24px; border-radius:12px; white-space:nowrap;" title="View Package Details & Inclusions">
                    ${icon("info")} Details
                  </button>
                </div>
                ${(p.inclusions && p.inclusions.length > 0)
                  ? `<p class="kiosk-card-desc">${p.inclusions.slice(0, 3).map((i) => `✓ ${escapeHtml(i.label || i.pinc_label || i)}`).join("&nbsp;&nbsp;•&nbsp;&nbsp;") + (p.inclusions.length > 3 ? ` +${p.inclusions.length - 3} more` : "")}</p>`
                  : (p.description ? `<p class="kiosk-card-desc">${escapeHtml(p.description)}</p>` : "")}
                <div class="kiosk-card-footer">
                  <span class="kiosk-price-tag">${peso(p.price_per_pax)}<span style="font-size:12px; font-weight:600; color:var(--text-muted); font-family:inherit;"> / ${p.is_set || isFoodSet(p.name) ? "set" : "pax"}</span></span>
                  <div style="display:flex; gap:6px; align-items:center;">
                    ${p.is_food_service ? '<span class="kiosk-status-pill" style="background:#06B6D4; color:#fff; font-weight:700;">Food &amp; Services</span>' : ""}
                    <span class="kiosk-status-pill">Min ${p.min_pax || 1} ${p.is_set || isFoodSet(p.name) ? "Set(s)" : "Pax"}</span>
                  </div>
                </div>
              </div>
            </div>
          `;
          }).join("") || `<div style="grid-column:1/-1; padding:24px; text-align:center; color:var(--text-muted); font-size:13px;">No packages found in this category.</div>`}
        </div>

        <div class="grid-2" style="margin-top:20px;">
          <div class="form-group">
            <label id="lbl-price-rate">Price Per Pax (₱)</label>
            <input type="number" class="form-control" id="e-price-per-pax" step="0.01" value="${d.package.pricePerPax || 0}">
          </div>
          <div class="form-group">
            <label>Package Base Total (₱) — Directly Editable</label>
            <input type="number" class="form-control" id="e-base-total" step="0.01" value="${d.package.baseTotal || 0}">
          </div>
        </div>
      `}
    </div>
  `;

  const dateInput = card.querySelector("#e-date");
  const timeInput = card.querySelector("#e-time");
  const endTimeInput = card.querySelector("#e-end-time");
  const paxInput = card.querySelector("#e-pax");
  const occasionSelect = card.querySelector("#e-occasion");
  const venueCityInput = card.querySelector("#e-venue-city");
  const venueStreetInput = card.querySelector("#e-venue-street");
  const venueResults = card.querySelector("#venue-results");

  // Date conflict checker
  const dateWarning = card.querySelector("#date-conflict-warning");
  const checkDateConflict = async (dateVal) => {
    if (!dateVal || !dateWarning) return;
    try {
      const bks = await api.getBookingsByDate(dateVal);
      if (bks && bks.length > 0) {
        dateWarning.style.display = "block";
        dateWarning.innerHTML = `
          <div style="display:flex; align-items:flex-start; gap:8px; margin-bottom:8px;">
            ${icon("alertTriangle")} <div><b>Notice:</b> ${bks.length} catering booking(s) already scheduled on this date. You may still proceed with reservation.</div>
          </div>
          <div style="display:flex; flex-direction:column; gap:6px;">
            ${bks.map((b) => `
              <div style="display:flex; flex-wrap:wrap; gap:10px; align-items:center; background:var(--card-bg); border:1px solid var(--border); border-radius:6px; padding:6px 10px; font-size:11.5px; font-weight:600; color:var(--text);">
                ${b.time ? `<span style="display:flex; align-items:center; gap:4px;">${icon("clock")} ${escapeHtml(b.time)}</span>` : ""}
                ${b.customer ? `<span style="display:flex; align-items:center; gap:4px;">${icon("users")} ${escapeHtml(b.customer)}</span>` : ""}
                ${b.venue ? `<span style="display:flex; align-items:center; gap:4px;">${icon("mapPin")} ${escapeHtml(b.venue)}</span>` : ""}
                <span style="display:flex; align-items:center; gap:4px;">${b.pax || 0} pax</span>
              </div>
            `).join("")}
          </div>
        `;
      } else {
        dateWarning.style.display = "none";
        dateWarning.innerHTML = "";
      }
    } catch (_) {
      dateWarning.style.display = "none";
      dateWarning.innerHTML = "";
    }
  };
  dateInput?.addEventListener("change", () => checkDateConflict(dateInput.value));
  if (dateInput?.value) checkDateConflict(dateInput.value);

  // Calendar button opens light calendar modal
  card.querySelector("#btn-open-calendar")?.addEventListener("click", () => {
    openLightCalendarModal((pickedDate) => {
      if (dateInput) {
        dateInput.value = pickedDate;
        d.event.date = pickedDate;
        checkDateConflict(pickedDate);
      }
    });
  });

  // Auto-focus date immediately when entering Step 2
  requestAnimationFrame(() => {
    dateInput?.focus();
  });

  // Date -> Time
  dateInput?.addEventListener("change", () => {
    if (dateInput.value) timeInput?.focus();
  });
  dateInput?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      timeInput?.focus();
    }
  });

  // Time -> Guest Count
  timeInput?.addEventListener("change", () => {
    if (timeInput.value) paxInput?.focus();
  });
  timeInput?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      paxInput?.focus();
    }
  });

  // Guest Count -> Occasion
  paxInput?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      occasionSelect?.focus();
    }
  });

  // Occasion -> Venue City (auto-switch Order Type if user picks "Food Set")
  occasionSelect?.addEventListener("change", () => {
    if (occasionSelect.value) {
      const occLower = occasionSelect.value.trim().toLowerCase();
      if (occLower === "food set" && d.flowType !== "food_set") {
        harvestStepPackageFields();
        d.flowType = "food_set";
        d.package.id = null;
        d.package.name = "";
        d.package.pricePerPax = 0;
        d.package.baseTotal = 0;
        d.event.occasion = "Food Set";
        renderStepPackage(card);
        return;
      }
      if ((occLower === "food and services" || occLower === "food & services") && d.flowType !== "food_service") {
        harvestStepPackageFields();
        d.flowType = "food_service";
        d.setSelections = [];
        if (!foodServicesCache.some(p => Number(p.id) === Number(d.package.id))) {
          d.package.id = null;
          d.package.name = "";
          d.package.pricePerPax = 0;
          d.package.baseTotal = 0;
        }
        d.event.occasion = "Food and Services";
        renderStepPackage(card);
        return;
      }
      venueCityInput?.focus();
    }
  });

  // Venue City Search and Selection -> Venue Street
  let vTimer = null;
  venueCityInput?.addEventListener("input", () => {
    clearTimeout(vTimer);
    vTimer = setTimeout(async () => {
      const q = venueCityInput.value;
      if (q.trim().length < 2) { venueResults.innerHTML = ""; return; }
      const results = await api.searchAddress(q);
      venueResults.innerHTML = results.map(
        (r) => `<div class="btn btn-secondary btn-block" style="margin-bottom:6px; text-align:left; justify-content:flex-start; font-size:13px;" data-addr="${escapeHtml(r.display_text)}">${icon("search")} ${escapeHtml(r.display_text)}</div>`
      ).join("");
      venueResults.querySelectorAll("[data-addr]").forEach((el) => {
        el.addEventListener("click", () => {
          venueCityInput.value = el.dataset.addr;
          venueResults.innerHTML = "";
          venueStreetInput?.focus();
        });
      });
    }, 250);
  });
  venueCityInput?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      venueStreetInput?.focus();
    }
  });

  // Venue Street -> Scroll to Package selection
  venueStreetInput?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      card.querySelector("#pkg-grid")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  });

  // Pickup / Drop-off time are opt-in via their checkboxes (same pattern as
  // the desktop app's chk_pickup_time / chk_dropoff_time).
  const pickupChk = card.querySelector("#e-pickup-enabled");
  const pickupTimeInput = card.querySelector("#e-pickup-time");
  const dropoffChk = card.querySelector("#e-dropoff-enabled");
  const dropoffTimeInput = card.querySelector("#e-dropoff-time");
  pickupChk?.addEventListener("change", () => { if (pickupTimeInput) pickupTimeInput.disabled = !pickupChk.checked; });
  dropoffChk?.addEventListener("change", () => { if (dropoffTimeInput) dropoffTimeInput.disabled = !dropoffChk.checked; });

  function harvestStepPackageFields() {
    d.event.date = card.querySelector("#e-date")?.value || d.event.date;
    d.event.time = card.querySelector("#e-time")?.value || d.event.time;
    d.event.endTime = card.querySelector("#e-end-time")?.value || d.event.endTime;
    const paxVal = Number(card.querySelector("#e-pax")?.value || 0);
    const numSetsVal = Number(card.querySelector("#e-num-sets")?.value || 0);
    if (d.flowType === "food_set") {
      d.event.numSets = paxVal || numSetsVal || d.event.numSets || 0;
      d.event.pax = d.event.numSets || 1;
    } else {
      if (paxVal > 0) d.event.pax = paxVal;
      d.event.numSets = numSetsVal;
    }
    d.event.occasion = (card.querySelector("#e-occasion")?.value || d.event.occasion || "").trim();
    d.event.venueStreet = (card.querySelector("#e-venue-street")?.value || "").trim();
    d.event.venueCity = (card.querySelector("#e-venue-city")?.value || "").trim();
    d.event.motif = (card.querySelector("#e-motif")?.value || "").trim() || d.event.motif;
    d.event.pickupTime = (card.querySelector("#e-pickup-enabled")?.checked && card.querySelector("#e-pickup-time")?.value) ? card.querySelector("#e-pickup-time").value : "";
    d.event.dropoffTime = (card.querySelector("#e-dropoff-enabled")?.checked && card.querySelector("#e-dropoff-time")?.value) ? card.querySelector("#e-dropoff-time").value : "";
  }

  // Order Type selector (Food Tray / Packages / Food Set) — switching type
  // rebuilds this step's branch pane (package grid / nothing / Sets A-E).
  card.querySelectorAll("[data-order-type]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const newType = btn.dataset.orderType;
      if (newType === d.flowType) return;
      harvestStepPackageFields();
      d.flowType = newType;
      if (newType === "food_set") {
        d.package.id = null;
        d.package.name = "";
        d.package.pricePerPax = 0;
        d.package.baseTotal = 0;
        if (!d.event.occasion || d.event.occasion.toLowerCase() === "general event" || d.event.occasion.toLowerCase() === "other special event") {
          d.event.occasion = "Food Set";
        }
      } else if (newType === "food_service") {
        d.setSelections = [];
        if (!d.event.occasion || d.event.occasion === "Food Set") {
          d.event.occasion = "Food and Services";
        }
        if (!foodServicesCache.some(p => Number(p.id) === Number(d.package.id))) {
          d.package.id = null;
          d.package.name = "";
          d.package.pricePerPax = 0;
          d.package.baseTotal = 0;
        }
      } else if (newType === "package") {
        d.setSelections = [];
        if (d.event.occasion === "Food Set" || d.event.occasion === "Food and Services") {
          d.event.occasion = "";
        }
        if (!packagesCache.some(p => Number(p.id) === Number(d.package.id))) {
          d.package.id = null;
          d.package.name = "";
          d.package.pricePerPax = 0;
          d.package.baseTotal = 0;
        }
      } else if (newType === "food_tray") {
        d.package.id = null;
        d.package.name = "";
        d.package.pricePerPax = 0;
        d.package.baseTotal = 0;
        d.setSelections = [];
      }
      renderStepPackage(card);
    });
  });

  if (d.flowType === "food_set") {
    wireFoodSetCards(card, d);
  }

  const priceInput = card.querySelector("#e-price-per-pax");
  const baseInput = card.querySelector("#e-base-total");
  let syncing = false;

  function syncFromPricePerPax() {
    if (syncing || !priceInput || !baseInput) return;
    syncing = true;
    const pax = Number(paxInput.value || 0);
    const price = Number(priceInput.value || 0);
    d.event.pax = pax;
    d.package.pricePerPax = price;
    baseInput.value = (price * (pax || 1)).toFixed(2);
    d.package.baseTotal = Number(baseInput.value);
    syncing = false;
    renderCart();
  }

  function syncFromBaseTotal() {
    if (syncing || !priceInput || !baseInput) return;
    syncing = true;
    const pax = Number(paxInput.value || 0);
    const base = Number(baseInput.value || 0);
    d.event.pax = pax;
    d.package.baseTotal = base;
    if (pax > 0) {
      priceInput.value = (base / pax).toFixed(2);
      d.package.pricePerPax = Number(priceInput.value);
    }
    syncing = false;
    renderCart();
  }

  if (d.flowType === "food_set") {
    const handleSetQtyInput = () => {
      const val = Math.max(0, Number(paxInput?.value || 0));
      d.event.numSets = val;
      d.event.pax = val || 1;
      const numSetsHidden = card.querySelector("#e-num-sets");
      if (numSetsHidden) numSetsHidden.value = val;
      updateFsSummary(card, d);
      renderCart();
    };
    paxInput?.addEventListener("input", handleSetQtyInput);
    paxInput?.addEventListener("change", handleSetQtyInput);
  } else {
    paxInput?.addEventListener("input", syncFromPricePerPax);
    priceInput?.addEventListener("input", syncFromPricePerPax);
    baseInput?.addEventListener("input", syncFromBaseTotal);
  }

  async function selectPackage(pkg) {
    card.querySelectorAll(".select-card").forEach((c) => {
      c.classList.remove("selected");
      c.querySelector(".kiosk-card-badge").innerHTML = icon("plus");
    });
    const selectedCard = card.querySelector(`.select-card[data-id="${pkg.id}"]`);
    if (selectedCard) {
      selectedCard.classList.add("selected");
      selectedCard.querySelector(".kiosk-card-badge").innerHTML = icon("checkCircle");
    }

    d.package.id = pkg.id;
    d.package.name = pkg.name;
    d.package.pricePerPax = pkg.price_per_pax;
    d.package.minPax = 1;
    d.package.description = pkg.description;

    // Package items: load the available items for this package.
    // Per client requirement: package menus must start UNCHECKED so the user explicitly chooses.
    try {
      d.package.items = await api.getPackageItems(pkg.id) || [];
    } catch (e) {
      d.package.items = [];
    }
    d.menuSelections = [];

    // Load this package's selection buckets (dish/dessert quotas). A package
    // with no buckets => unlimited selection (legacy behavior, no enforcement).
    try {
      d.package.buckets = await api.getPackageBuckets(pkg.id) || [];
    } catch (e) {
      d.package.buckets = [];
    }

    const isSet = isFoodSet(pkg.name);
    const qtyLbl = card.querySelector("#lbl-order-qty");
    if (qtyLbl) qtyLbl.textContent = isSet ? "No. of Sets (Min: 1 Set) *" : "No. of Pax *";
    const hintLbl = card.querySelector("#lbl-order-hint");
    if (hintLbl) hintLbl.textContent = isSet ? "Specify target number of sets, then choose sets below. Minimum order: 1 set." : "Enter the total number of guests (pax).";
    const priceRateLbl = card.querySelector("#lbl-price-rate");
    if (priceRateLbl) priceRateLbl.textContent = isSet ? "Price Per Set (₱)" : "Price Per Pax (₱)";

    const occasionSelect = card.querySelector("#e-occasion");
    if (isSet) {
      if (occasionSelect) {
        const curOcc = (occasionSelect.value || "").trim().toLowerCase();
        if (!curOcc || curOcc === "general event" || curOcc === "other special event") {
          let found = Array.from(occasionSelect.options).some(o => o.value.toLowerCase() === "food set");
          if (!found) {
            const opt = document.createElement("option");
            opt.value = "Food Set";
            opt.textContent = "Food Set";
            occasionSelect.appendChild(opt);
          }
          occasionSelect.value = "Food Set";
          d.event.occasion = "Food Set";
        }
      } else {
        d.event.occasion = "Food Set";
      }
    }

    const currentPax = Number(paxInput.value || 0);
    if (isSet && currentPax > 50) {
      d.event.pax = Number(pkg.min_pax || 1);
      paxInput.value = d.event.pax;
    } else if (!isSet && currentPax <= 1) {
      d.event.pax = Number(pkg.min_pax || 60);
      paxInput.value = d.event.pax;
    } else if (currentPax < 1) {
      d.event.pax = 1;
      paxInput.value = 1;
    }
    priceInput.value = pkg.price_per_pax;
    syncFromPricePerPax();
  }

  card.querySelectorAll("#pkg-grid .select-card").forEach((el) => {
    el.addEventListener("click", (e) => {
      if (e.target.closest(".btn-view-pkg-details")) return;
      const activeCache = d.flowType === "food_service" ? foodServicesCache : packagesCache;
      const pkg = activeCache.find((p) => String(p.id) === el.dataset.id);
      if (pkg) selectPackage(pkg);
    });
  });

  card.querySelectorAll(".btn-view-pkg-details").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const activeCache = d.flowType === "food_service" ? foodServicesCache : packagesCache;
      const pkg = activeCache.find((p) => String(p.id) === btn.dataset.pkgDetails);
      if (pkg) openPackageDetailsModal(pkg, selectPackage);
    });
  });

  footer("Next Step", () => {
    harvestStepPackageFields();
    const venueCombined = [d.event.venueStreet, d.event.venueCity].filter(Boolean).join(", ");
    d.event.venue = venueCombined || "To be followed";
    if (priceInput) d.package.pricePerPax = Number(priceInput.value || 0);
    if (baseInput) d.package.baseTotal = Number(baseInput.value || 0);

    if (!d.event.date) { toast("Event date is required.", "error"); return; }

    if (d.flowType === "food_set") {
      const totalQty = setSelectionsTotalQty(d);
      if (totalQty <= 0) { toast("Please select at least 1 Food Set (qty > 0) to continue.", "error"); return; }
      const targetSets = Number(d.event.numSets || 0);
      if (targetSets > 0 && totalQty !== targetSets) {
        toast(`Please select exactly ${targetSets} set(s) to match No. of Sets (currently ${totalQty} selected).`, "error");
        return;
      }
      d.event.numSets = totalQty;
      d.event.pax = totalQty;
    } else if (d.flowType === "food_tray") {
      // Food Tray: no package required — base total may be set manually here
      // or left at 0 and finished via priced add-on dishes on the Menu step.
    } else if (!d.package.id && !d.package.baseTotal) {
      toast("Please choose a package or set base total.", "error");
      return;
    }
    wizard.step = 3;
    render();
  });

  // Wire sticky top Next button to trigger the bottom #wiz-next (so all validation runs)
  const stickyPkgTopBtn = card.querySelector("#sticky-pkg-next-top");
  if (stickyPkgTopBtn) {
    stickyPkgTopBtn.addEventListener("click", () => {
      const wizNext = document.getElementById("wiz-next");
      if (wizNext) wizNext.click();
    });
  }
}

// ── Step 3: Menu & Add-ons (Mix & Match) ─────────────────────────────

async function renderStepMenu(card) {
  const d = wizard.draft;
  card.innerHTML = `<h2 style="margin:0 0 10px;">${icon("utensils")} Menu Selection</h2><p style="color:var(--text-muted);">Fetching dishes from Live Database…</p>`;
  try {
    menuGroupedCache = await api.getMenuItemsGrouped();
  } catch (err) {
    card.innerHTML = `
      <div style="padding:36px; text-align:center;">
        <div style="display:inline-flex; align-items:center; justify-content:center; width:56px; height:56px; border-radius:50%; background:rgba(239,68,68,0.15); color:#EF4444; margin-bottom:12px;">${icon("alertCircle")}</div>
        <h3 style="color:#EF4444; margin:0 0 8px;">Live Central Database Disconnected</h3>
        <p style="color:var(--text-muted); max-width:460px; margin:0 auto 20px; font-size:14px; line-height:1.5;">
          Tablet is configured to <b>strictly fetch data only from the Live Central Database</b>. Local offline dishes are disabled. Ensure Wi-Fi ARISE! is active and server is running at 192.168.1.10.
        </p>
        <button class="btn btn-primary" id="retry-live-menu" style="display:inline-flex; align-items:center; gap:6px;">${icon("refresh")} Retry Live Connection</button>
      </div>
    `;
    card.querySelector("#retry-live-menu")?.addEventListener("click", () => renderStepMenu(card));
    return;
  }

  const selectedIds = new Set(d.menuSelections.map((m) => m.menu_item_id));

  // Sort categories by admin-defined display order from api.getMenuCategories()
  let adminCats = [];
  try {
    adminCats = await api.getMenuCategories();
  } catch (_) {}
  const rank = new Map(adminCats.map((name, i) => [String(name).toLowerCase().trim(), i]));
  const sortCatFn = (a, b) => {
    const keyA = String(a).toLowerCase().trim();
    const keyB = String(b).toLowerCase().trim();
    const ra = rank.has(keyA) ? rank.get(keyA) : 999;
    const rb = rank.has(keyB) ? rank.get(keyB) : 999;
    if (ra !== rb) return ra - rb;
    return String(a).localeCompare(String(b));
  };

  const categories = Object.keys(menuGroupedCache).sort(sortCatFn);

  // Load this package's items if not loaded
  let pkgItems = (d.package && Array.isArray(d.package.items)) ? d.package.items : [];
  if ((!pkgItems || !pkgItems.length) && d.package && d.package.id) {
    try {
      pkgItems = await api.getPackageItems(d.package.id) || [];
      d.package.items = pkgItems;
    } catch (_) {}
  }

  // ── Selection buckets (dish/dessert quotas) ──────────────────────────
  // A package with buckets limits how many dishes may be picked per bucket
  // ("up to N"). No buckets => unlimited (legacy behavior).
  const pkgBuckets = (d.package && Array.isArray(d.package.buckets)) ? d.package.buckets : [];
  const hasBuckets = pkgBuckets.length > 0;
  const _catBucket = {};
  for (const b of pkgBuckets) for (const c of (b.categories || [])) _catBucket[String(c).toLowerCase().trim()] = b;
  const bucketById = (id) => pkgBuckets.find((b) => Number(b.id) === Number(id));
  const bucketOfItem = (item) => {
    if (!item) return null;
    const bId = item.bucket_id ?? item.pi_bucket_id;
    if (bId !== undefined && bId !== null) {
      const found = bucketById(bId);
      if (found) return found;
    }
    return _catBucket[String(item.category || "").toLowerCase().trim()] || null;
  };
  const bucketOf = (cat) => _catBucket[String(cat || "").toLowerCase().trim()] || null;
  const countInBucket = (b) => d.menuSelections.filter((m) => bucketOfItem(m) === b).length;

  // Build a lookup map of all menu items (for image and description enrichment)
  const allMenuItemsMap = new Map();
  for (const list of Object.values(menuGroupedCache)) {
    for (const it of list) {
      if (it.menu_item_id) allMenuItemsMap.set(String(it.menu_item_id), it);
      if (it.name) allMenuItemsMap.set(String(it.name).toLowerCase().trim(), it);
    }
  }

  // If a package is active, per client requirement: ONLY display menus that belong to that package!
  let visibleEntries = [];
  if ((d.flowType === "package" || d.flowType === "food_service") && pkgItems.length > 0) {
    if (hasBuckets) {
      visibleEntries = pkgBuckets.map((bucket) => {
        const items = pkgItems.filter((it) => bucketOfItem(it) === bucket).map((it) => {
          const detail = allMenuItemsMap.get(String(it.menu_item_id)) || allMenuItemsMap.get(String(it.name || it.item_name || "").toLowerCase().trim()) || {};
          return {
            menu_item_id: it.menu_item_id || it.id,
            name: it.name || it.item_name,
            category: bucket.name,
            price: 0,
            image: detail.image || it.image || "",
            description: detail.description || it.description || "",
            bucket_id: bucket.id,
          };
        });
        return [bucket.name, items];
      }).filter(([, arr]) => arr.length > 0);

      const unassigned = pkgItems.filter((it) => !bucketOfItem(it)).map((it) => {
        const detail = allMenuItemsMap.get(String(it.menu_item_id)) || allMenuItemsMap.get(String(it.name || it.item_name || "").toLowerCase().trim()) || {};
        return {
          menu_item_id: it.menu_item_id || it.id,
          name: it.name || it.item_name,
          category: it.category || "Main Course",
          price: 0,
          image: detail.image || it.image || "",
          description: detail.description || it.description || "",
        };
      });
      if (unassigned.length > 0) {
        visibleEntries.push(["Other Dishes", unassigned]);
      }
    } else {
      const catMap = {};
      pkgItems.forEach((it) => {
        const cat = it.category || "Main Course";
        if (!catMap[cat]) catMap[cat] = [];
        const detail = allMenuItemsMap.get(String(it.menu_item_id)) || allMenuItemsMap.get(String(it.name || it.item_name || "").toLowerCase().trim()) || {};
        catMap[cat].push({
          menu_item_id: it.menu_item_id || it.id,
          name: it.name || it.item_name,
          category: cat,
          price: 0,
          image: detail.image || it.image || "",
          description: detail.description || it.description || "",
        });
      });
      visibleEntries = Object.entries(catMap).sort(([cA], [cB]) => sortCatFn(cA, cB));
    }
  } else {
    // Non-package flows (custom or food set): full menu
    visibleEntries = Object.entries(menuGroupedCache)
      .filter(([cat]) => !hasBuckets || bucketOf(cat))
      .sort(([catA], [catB]) => sortCatFn(catA, catB));
  }

  const visibleCategories = visibleEntries.map(([cat]) => cat);
  const visibleItemsMap = new Map(visibleEntries);
  const totalAll = visibleEntries.reduce((sum, [, arr]) => sum + (arr ? arr.length : 0), 0);
  const isFoodSet = d.flowType === "food_set";
  const totalReplacementsNeeded = isFoodSet ? (d.setSelections || []).reduce((sum, s) => sum + (s.removedCount || 0), 0) : 0;

  card.innerHTML = `
    <div class="kiosk-menu-header-row" style="display:flex; justify-content:space-between; align-items:center; gap:12px; margin-bottom:12px; flex-wrap:wrap;">
      <div class="kiosk-menu-header-info" style="flex:1; min-width:220px;">
        <h2 style="margin:0 0 4px; display:flex; align-items:center; gap:10px;">
          ${icon("utensils")} ${isFoodSet ? "Food Set Menu &amp; Replacements" : "Mix &amp; Match Menu Dishes"}
        </h2>
        <p style="color:var(--text-muted); margin:0; font-size:13px;">
          ${isFoodSet
            ? (totalReplacementsNeeded > 0
                ? `You removed dishes from your set. Select <b>exactly ${totalReplacementsNeeded} replacement dish${totalReplacementsNeeded > 1 ? "es" : ""}</b> below.`
                : "All standard dishes included in your Food Set. You can select optional add-ons below.")
            : "Select the dishes for your catering buffet. Tap dish photo or card to add or remove."}
        </p>
      </div>
      <div style="display:flex; align-items:center; gap:8px;">
        <button type="button" class="btn btn-primary" id="sticky-next-btn-top" style="padding:10px 20px; font-weight:800; display:inline-flex; align-items:center; gap:8px; box-shadow:0 4px 14px var(--accent-glow);">
          Next Step ${icon("arrowRight")}
        </button>
      </div>
    </div>

    ${isFoodSet ? `
      <!-- Food Set Replacement Status Banner -->
      <div class="card card-elevated" id="fs-menu-status-banner" style="margin-bottom:14px; border:1.5px solid var(--accent); padding:16px 20px; background:linear-gradient(135deg, rgba(225,29,72,0.06) 0%, var(--card) 100%); border-radius:12px;">
        <div style="display:flex; justify-content:space-between; align-items:flex-start; flex-wrap:wrap; gap:12px;">
          <div style="flex:1; min-width:260px;">
            <h3 style="margin:0 0 6px; font-size:16px; display:flex; align-items:center; gap:8px;">
              ${icon("utensils")} Food Set: ${(d.setSelections || []).map((s) => `${escapeHtml(s.name)} (x${s.quantity})`).join(", ") || "None"}
            </h3>
            <div style="font-size:12.5px; color:var(--text-muted); line-height:1.6;">
              ${(d.setSelections || []).map((s) => `
                <div>
                  <b style="color:var(--text);">${escapeHtml(s.name)} Selected Dishes:</b>
                  ${(s.dishes || []).map((dd) => `<span class="pill pill-paid" style="font-size:11px; margin-right:4px; padding:2px 7px;">${escapeHtml(dd.name)}</span>`).join("")}
                  ${(s.removedDishes && s.removedDishes.length > 0) ? `
                    <div style="color:var(--danger,#ef4444); font-size:11.5px; margin-top:2px;">
                      ✕ Removed from set: ${s.removedDishes.map((r) => escapeHtml(r.name)).join(", ")}
                    </div>
                  ` : ""}
                </div>
              `).join("")}
            </div>
          </div>
          <div>
            <button type="button" class="btn btn-outline" id="btn-re-customize-food-set" style="font-size:12px; font-weight:700; display:inline-flex; align-items:center; gap:6px;">
              ${icon("settings")} Customize Set Dishes
            </button>
          </div>
        </div>

        <div style="margin-top:12px; padding-top:10px; border-top:1px solid var(--border); display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px;">
          ${totalReplacementsNeeded > 0 ? `
            <div style="display:flex; align-items:center; gap:10px; flex-wrap:wrap;">
              <span class="pill ${d.menuSelections.length === totalReplacementsNeeded ? 'pill-paid' : 'pill-partial'}" id="fs-rep-pill-badge" style="font-size:13px; font-weight:800; padding:6px 12px;">
                🔄 Replacements: <span id="fs-replacement-count">${d.menuSelections.length}</span> / ${totalReplacementsNeeded} Selected
              </span>
              <span id="fs-rep-status-text" style="font-size:12.5px; color:${d.menuSelections.length === totalReplacementsNeeded ? 'var(--success)' : 'var(--gold)'}; font-weight:700;">
                ${d.menuSelections.length === totalReplacementsNeeded
                  ? `✓ Exactly ${totalReplacementsNeeded} replacement dish(es) selected! Ready to proceed.`
                  : `⚠️ Choose ${totalReplacementsNeeded - d.menuSelections.length} more replacement dish(es) from the menu below.`}
              </span>
            </div>
          ` : `
            <div style="font-size:12.5px; color:var(--success); font-weight:700; display:flex; align-items:center; gap:6px;">
              ${icon("checkCircle")} All standard dishes included in your Food Set. No replacements needed.
            </div>
          `}
        </div>
      </div>
    ` : ""}

    <!-- Live Search Bar & Category Navigation (STICKY ON SCROLL) -->
    <div class="kiosk-menu-sticky-filter-bar" id="kiosk-menu-sticky-filter-bar">
      <div style="display:flex; gap:10px; align-items:center; margin-bottom:10px; flex-wrap:wrap;">
        <div style="position:relative; flex:1; min-width:220px;">
          <input type="text" class="form-control" id="menu-dish-search" placeholder="Search dish name, ingredients or category…" style="padding-left:36px; padding-right:32px; height:40px; font-size:13.5px; border-radius:20px;">
          <span style="position:absolute; left:12px; top:50%; transform:translateY(-50%); color:var(--text-muted); pointer-events:none;">${icon("search")}</span>
          <button type="button" id="menu-dish-search-clear" style="display:none; position:absolute; right:10px; top:50%; transform:translateY(-50%); background:transparent; border:none; color:var(--text-muted); cursor:pointer; font-size:14px; padding:2px 6px; display:inline-flex; align-items:center;">${icon("close")}</button>
        </div>
        <div id="search-match-count" style="display:none; font-size:12.5px; color:var(--gold); font-weight:700;"></div>
      </div>

      <!-- Quick Category Filter Bar with Dynamic Dish Counts -->
      <div class="kiosk-cat-bar" id="kiosk-cat-bar">
        <button type="button" class="kiosk-cat-pill active" data-cat="all">
          All Dishes (${totalAll})
          <span class="pill pill-partial" style="padding:2px 7px; font-size:11px;" id="all-selected-count">${totalAll}</span>
        </button>
        ${visibleCategories.map((cat, idx) => {
          const catTotal = (visibleItemsMap.get(cat) || []).length;
          return `
            <button type="button" class="kiosk-cat-pill" data-cat="${escapeHtml(cat)}">
              <span class="cat-pill-order-badge" style="display:inline-flex; align-items:center; justify-content:center; min-width:20px; height:20px; padding:0 5px; border-radius:10px; background:rgba(0,0,0,0.08); font-size:11px; font-weight:800; margin-right:6px;">${idx + 1}</span>
              ${escapeHtml(cat)} (${catTotal})
              <span class="pill pill-partial" style="padding:2px 7px; font-size:11px;" data-pill-count="${escapeHtml(cat)}" data-cat-total="${catTotal}">${catTotal}</span>
            </button>
          `;
        }).join("")}
      </div>
      ${hasBuckets ? `
      <div class="kiosk-bucket-bar" id="kiosk-bucket-bar" style="display:flex; gap:10px; flex-wrap:wrap; margin-top:10px;">
        ${pkgBuckets.map((b, i) => {
          const limit = Number(b.limit || 0);
          return `
          <div class="bucket-progress-pill" data-bucket-idx="${i}" title="Tap a dish from ${escapeHtml(b.name)} once full to swap it out.">
            <div class="bucket-progress-top">
              <span class="bucket-progress-name">${escapeHtml(b.name)}</span>
              <span class="bucket-progress-count"><span data-bucket-count="${i}">0</span> / ${limit}</span>
              <span class="bucket-progress-check" data-bucket-check="${i}" style="display:none;">${icon("checkCircle")}</span>
            </div>
            <div class="bucket-progress-track">
              <div class="bucket-progress-fill" data-bucket-fill="${i}" style="width:0%;"></div>
            </div>
          </div>
        `;
        }).join("")}
      </div>` : ""}
    </div>

    <div id="menu-categories-container">
      ${visibleEntries.map(([cat, items], idx) => `
        <div class="kiosk-category-section" id="cat-sec-${escapeHtml(cat.replace(/[^a-zA-Z0-9]/g, "-"))}" data-category-name="${escapeHtml(cat.toLowerCase())}" style="margin-bottom:28px;">
          <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:14px; border-bottom:1.5px solid var(--border); padding-bottom:8px;">
            <h4 style="margin:0; font-size:17px; font-weight:800; color:var(--text); display:flex; align-items:center; gap:8px;">
              <span style="display:inline-flex; align-items:center; justify-content:center; width:26px; height:26px; border-radius:50%; background:var(--primary,#2563eb); color:#fff; font-size:12px; font-weight:800;">${idx + 1}</span>
              ${escapeHtml(cat)}
            </h4>
            <span class="pill pill-partial" data-count-for="${escapeHtml(cat)}">0 Selected</span>
          </div>
          <div class="kiosk-grid">
            ${items.map((it) => {
              const isSel = selectedIds.has(it.menu_item_id);
              let priceDisplay = it.price ? `+ ${peso(it.price)}` : `<span style="font-size:13px; color:var(--success); font-weight:700;">Included</span>`;
              let statusDisplay = it.price ? "Add-on" : "Buffet Included";
              if (isFoodSet) {
                const isAlreadyInSet = (d.setSelections || []).some((s) => (s.dishes || []).some((dd) => (dd.name || '').toLowerCase() === (it.name || '').toLowerCase()));
                if (isSel) {
                  priceDisplay = `<span style="font-size:13px; color:var(--success); font-weight:700;">Set Replacement</span>`;
                  statusDisplay = "Replacement (Included)";
                } else if (isAlreadyInSet) {
                  priceDisplay = `<span style="font-size:13px; color:var(--success); font-weight:700;">Included in Set</span>`;
                  statusDisplay = "Set Default";
                } else if (totalReplacementsNeeded > 0) {
                  priceDisplay = `<span style="font-size:13px; color:var(--gold); font-weight:700;">Free Swap</span>`;
                  statusDisplay = "Available Replacement";
                }
              }
              return `
                <div class="kiosk-food-card select-card ${isSel ? "selected" : ""}" data-item-id="${it.menu_item_id}" data-item-name="${escapeHtml((it.name || '').toLowerCase())}" data-item-desc="${escapeHtml((it.description || '').toLowerCase())}" data-item-cat="${escapeHtml(cat.toLowerCase())}">
                  <div class="kiosk-card-img-wrap">
                    ${it.image ? `<img src="${it.image}" alt="${escapeHtml(it.name)}" class="kiosk-card-img">` : `
                      <div class="kiosk-card-placeholder">
                        ${icon("utensils")}
                        <span style="font-size:11px; font-weight:700; opacity:0.85;">${escapeHtml(cat)}</span>
                      </div>
                    `}
                    <div class="kiosk-card-badge item-check-badge">
                      ${isSel ? icon("checkCircle") : icon("plus")}
                    </div>
                  </div>
                  <div class="kiosk-card-body">
                    <div style="display:flex; justify-content:space-between; align-items:flex-start; gap:8px;">
                      <h4 class="kiosk-card-title">${escapeHtml(it.name)}</h4>
                      <button type="button" class="btn btn-ghost btn-view-dish-details" data-dish-details="${it.menu_item_id}" style="padding:3px 8px; font-size:11px; height:24px; border-radius:12px; white-space:nowrap; flex-shrink:0;" title="View Dish Details & Photo">
                        ${icon("info")} Details
                      </button>
                    </div>
                    <p class="kiosk-card-desc">${escapeHtml(it.description || "Freshly prepared catering specialty.")}</p>
                    <div class="kiosk-card-footer">
                      <span class="kiosk-price-tag">${priceDisplay}</span>
                      <span class="kiosk-status-pill">${statusDisplay}</span>
                    </div>
                  </div>
                </div>
              `;
            }).join("")}
          </div>
        </div>
      `).join("") || "<p style='color:var(--text-muted);'>No menu items available.</p>"}
    </div>
    <div id="menu-no-search-results" style="display:none; padding:48px 24px; text-align:center; color:var(--text-muted);">
      <div style="display:inline-flex; align-items:center; justify-content:center; width:52px; height:52px; border-radius:50%; background:var(--input-bg); margin-bottom:8px; color:var(--text-muted);">${icon("search")}</div>
      <h3 style="margin:0 0 6px; color:var(--text);">No dishes found</h3>
      <p style="margin:0 0 16px; font-size:13.5px;">Try searching for a different dish name or category.</p>
      <button type="button" class="btn btn-secondary" id="btn-clear-search-empty">Clear Search Filter</button>
    </div>

    <!-- Your Selections Tray: always-visible sticky review/undo bar, sits above the step footer -->
    <div class="kiosk-selection-tray" id="kiosk-selection-tray">
      <button type="button" class="tray-toggle-btn" id="tray-toggle-btn">
        <span class="tray-toggle-text">
          <span id="tray-toggle-label">Your selections (0)</span>
        </span>
        <span class="tray-toggle-chevron" id="tray-toggle-chevron">&#9652;</span>
      </button>
      <div class="tray-chips-wrap" id="tray-chips-wrap"></div>
    </div>
  `;

  // Wire re-customize button if on Food Set flow
  card.querySelector("#btn-re-customize-food-set")?.addEventListener("click", async () => {
    const sets = d.setSelections || [];
    if (!sets.length) return;
    const firstSet = sets[0];
    const fullSet = foodSetsCache.find((s) => Number(s.id) === Number(firstSet.set_id)) || firstSet;
    await openFoodSetCustomizeModal(fullSet, firstSet, card, () => {
      const newNeeded = (d.setSelections || []).reduce((sum, s) => sum + (s.removedCount || 0), 0);
      if (d.menuSelections.length > newNeeded) {
        d.menuSelections = d.menuSelections.slice(0, newNeeded);
      }
      renderStepMenu(card);
    });
  });

  // Search logic
  const searchInput = card.querySelector("#menu-dish-search");
  const clearBtn = card.querySelector("#menu-dish-search-clear");
  const matchCountEl = card.querySelector("#search-match-count");
  const noResultsEl = card.querySelector("#menu-no-search-results");
  const foodCards = card.querySelectorAll(".kiosk-food-card");
  const categorySections = card.querySelectorAll(".kiosk-category-section");

  const filterDishes = () => {
    const q = (searchInput?.value || "").toLowerCase().trim();
    if (clearBtn) clearBtn.style.display = q ? "block" : "none";

    let visibleCount = 0;
    categorySections.forEach((sec) => {
      let secHasVisible = false;
      const cardsInSec = sec.querySelectorAll(".kiosk-food-card");
      cardsInSec.forEach((c) => {
        const name = c.dataset.itemName || "";
        const desc = c.dataset.itemDesc || "";
        const cat = c.dataset.itemCat || "";
        const matches = !q || name.includes(q) || desc.includes(q) || cat.includes(q);
        c.style.display = matches ? "" : "none";
        if (matches) {
          secHasVisible = true;
          visibleCount++;
        }
      });
      sec.style.display = secHasVisible ? "" : "none";
    });

    if (q) {
      matchCountEl.style.display = "block";
      matchCountEl.textContent = `${visibleCount} dish${visibleCount === 1 ? "" : "es"} found`;
    } else {
      matchCountEl.style.display = "none";
    }

    if (noResultsEl) {
      noResultsEl.style.display = visibleCount === 0 ? "block" : "none";
    }
  };

  searchInput?.addEventListener("input", filterDishes);
  clearBtn?.addEventListener("click", () => {
    if (searchInput) {
      searchInput.value = "";
      filterDishes();
      searchInput.focus();
    }
  });
  card.querySelector("#btn-clear-search-empty")?.addEventListener("click", () => {
    if (searchInput) {
      searchInput.value = "";
      filterDishes();
    }
  });

  // Smooth scroll to category on pill click
  card.querySelectorAll(".kiosk-cat-pill").forEach((pill) => {
    pill.addEventListener("click", () => {
      card.querySelectorAll(".kiosk-cat-pill").forEach((p) => p.classList.remove("active"));
      pill.classList.add("active");
      const cat = pill.dataset.cat;
      if (cat === "all") {
        if (searchInput) { searchInput.value = ""; filterDishes(); }
        card.querySelector("#menu-categories-container")?.scrollIntoView({ behavior: "smooth", block: "start" });
        return;
      }
      const targetSec = card.querySelector(`#cat-sec-${cat.replace(/[^a-zA-Z0-9]/g, "-")}`);
      if (targetSec) {
        targetSec.scrollIntoView({ behavior: "smooth", block: "start" });
      }
    });
  });

  function updateCounts() {
    const counts = {};
    for (const m of d.menuSelections) counts[m.category] = (counts[m.category] || 0) + 1;
    card.querySelectorAll("[data-count-for]").forEach((el) => {
      const cat = el.dataset.countFor;
      const catTotal = (visibleItemsMap.get(cat) || []).length;
      const cnt = counts[cat] || 0;
      el.textContent = cnt > 0 ? `${cnt} / ${catTotal} Selected` : `0 / ${catTotal} Selected`;
      el.className = `pill ${cnt > 0 ? "pill-paid" : "pill-partial"}`;
    });
    card.querySelectorAll("[data-pill-count]").forEach((el) => {
      const cat = el.dataset.pillCount;
      const catTotal = Number(el.dataset.catTotal) || (visibleItemsMap.get(cat) || []).length;
      const cnt = counts[cat] || 0;
      if (cnt > 0) {
        el.textContent = `${cnt} / ${catTotal}`;
        el.className = "pill pill-paid";
      } else {
        el.textContent = catTotal;
        el.className = "pill pill-partial";
      }
    });
    const allPill = card.querySelector("#all-selected-count");
    if (allPill) {
      const selTotal = d.menuSelections.length;
      if (selTotal > 0) {
        allPill.textContent = `${selTotal} / ${totalAll}`;
        allPill.className = "pill pill-paid";
      } else {
        allPill.textContent = totalAll;
        allPill.className = "pill pill-partial";
      }
    }
    if (hasBuckets) {
      pkgBuckets.forEach((b, i) => {
        const limit = Number(b.limit) || 0;
        const cnt = countInBucket(b);
        const isComplete = limit > 0 && cnt >= limit;
        const cntEl = card.querySelector(`[data-bucket-count="${i}"]`);
        if (cntEl) cntEl.textContent = String(cnt);
        const fillEl = card.querySelector(`[data-bucket-fill="${i}"]`);
        if (fillEl) fillEl.style.width = `${limit > 0 ? Math.min(100, (cnt / limit) * 100) : 0}%`;
        const pillEl = card.querySelector(`[data-bucket-idx="${i}"]`);
        if (pillEl) pillEl.classList.toggle("complete", isComplete);
        const checkEl = card.querySelector(`[data-bucket-check="${i}"]`);
        if (checkEl) checkEl.style.display = isComplete ? "inline-flex" : "none";
      });
    }

    if (isFoodSet && totalReplacementsNeeded > 0) {
      const cntEl = card.querySelector("#fs-replacement-count");
      if (cntEl) cntEl.textContent = String(d.menuSelections.length);
      const repBadge = card.querySelector("#fs-rep-pill-badge");
      if (repBadge) {
        repBadge.className = `pill ${d.menuSelections.length === totalReplacementsNeeded ? 'pill-paid' : 'pill-partial'}`;
      }
      const statusText = card.querySelector("#fs-rep-status-text");
      if (statusText) {
        if (d.menuSelections.length === totalReplacementsNeeded) {
          statusText.style.color = "var(--success)";
          statusText.textContent = `✓ Exactly ${totalReplacementsNeeded} replacement dish(es) selected! Ready to proceed.`;
        } else {
          statusText.style.color = "var(--gold)";
          statusText.textContent = `⚠️ Choose ${totalReplacementsNeeded - d.menuSelections.length} more replacement dish(es) from the menu below.`;
        }
      }
      const wizNext = document.getElementById("wiz-next");
      if (wizNext) {
        wizNext.textContent = d.menuSelections.length < totalReplacementsNeeded
          ? `Select Replacements (${d.menuSelections.length}/${totalReplacementsNeeded})`
          : `Next: Event Add-ons (${d.menuSelections.length} Replacements Chosen)`;
      }
    }

    renderTray();
  }
  window._updateStep3Counts = updateCounts;

  // ── "Your selections" tray: always-visible review/undo list ──────────
  function renderTray() {
    const trayWrap = card.querySelector("#tray-chips-wrap");
    const toggleLabel = card.querySelector("#tray-toggle-label");
    if (!trayWrap || !toggleLabel) return;

    const total = d.menuSelections.length;
    const capLabel = isFoodSet && totalReplacementsNeeded > 0 ? `${total}/${totalReplacementsNeeded}` : `${total}`;
    toggleLabel.textContent = `Your selections (${capLabel})`;

    if (total === 0) {
      trayWrap.innerHTML = `<p class="tray-empty-msg">No dishes selected yet. Tap a dish card above to add it here.</p>`;
      return;
    }

    // Group selections by bucket name (falls back to replacement/category label)
    const groups = new Map();
    for (const m of d.menuSelections) {
      const b = bucketOfItem(m);
      const groupName = b ? b.name : (isFoodSet ? "Replacement Dishes" : (m.category || "Selections"));
      if (!groups.has(groupName)) groups.set(groupName, []);
      groups.get(groupName).push(m);
    }

    trayWrap.innerHTML = Array.from(groups.entries()).map(([groupName, sels]) => `
      <div class="tray-group">
        <span class="tray-group-label">${escapeHtml(groupName)}</span>
        <div class="tray-group-chips">
          ${sels.map((sel) => `
            <span class="tray-chip" data-tray-chip-id="${escapeHtml(String(sel.menu_item_id))}">
              ${escapeHtml(sel.item_name || "")}
              <button type="button" class="tray-chip-remove" data-tray-remove="${escapeHtml(String(sel.menu_item_id))}" title="Remove this selection">${icon("close")}</button>
            </span>
          `).join("")}
        </div>
      </div>
    `).join("");

    trayWrap.querySelectorAll("[data-tray-remove]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        removeSelectionById(btn.dataset.trayRemove);
        updateCounts();
        renderCart();
      });
    });
  }

  let trayCollapsed = false;
  card.querySelector("#tray-toggle-btn")?.addEventListener("click", () => {
    trayCollapsed = !trayCollapsed;
    card.querySelector("#kiosk-selection-tray")?.classList.toggle("collapsed", trayCollapsed);
    const chevronEl = card.querySelector("#tray-toggle-chevron");
    if (chevronEl) chevronEl.innerHTML = trayCollapsed ? "&#9662;" : "&#9652;";
  });

  // ── Shared selection helpers (grid taps, dish-details modal, tray chips) ──
  function setCardSelected(itemId, selected) {
    const cardEl = card.querySelector(`.select-card[data-item-id="${itemId}"]`);
    if (!cardEl) return;
    cardEl.classList.toggle("selected", selected);
    const badge = cardEl.querySelector(".item-check-badge");
    if (badge) badge.innerHTML = selected ? icon("checkCircle") : icon("plus");
  }

  function removeSelectionById(itemId) {
    const idx = d.menuSelections.findIndex((m) => String(m.menu_item_id) === String(itemId));
    if (idx === -1) return null;
    const [removed] = d.menuSelections.splice(idx, 1);
    setCardSelected(itemId, false);
    return removed;
  }

  function addSelectionFor(item) {
    if (isFoodSet) {
      d.menuSelections.push({
        menu_item_id: item.menu_item_id,
        item_name: item.name,
        category: item.category,
        price: totalReplacementsNeeded > 0 ? 0 : Number(item.price || 0),
        is_replacement: totalReplacementsNeeded > 0,
        quantity: 1,
      });
    } else {
      d.menuSelections.push({ menu_item_id: item.menu_item_id, item_name: item.name, category: item.category, price: Number(item.price || 0), quantity: 1, bucket_id: item.bucket_id });
    }
    setCardSelected(item.menu_item_id, true);
  }

  // Swap sheet: shown when a bucket (or replacement quota) with more than one
  // slot is already full. Lists current occupants; tapping one removes it and
  // adds the newly-tapped dish. Cancel closes without any change.
  function openSwapSheet(label, currentSelections, item) {
    const modalId = "menu-swap-sheet-modal";
    const bodyHtml = `
      <p style="color:var(--text-muted); font-size:13.5px; margin:0 0 14px; line-height:1.5;">
        <b>${escapeHtml(label)}</b> already has the maximum allowed. Tap a dish below to remove it and add <b>${escapeHtml(item.name)}</b> instead.
      </p>
      <div style="display:flex; flex-direction:column; gap:8px;">
        ${currentSelections.map((sel) => `
          <button type="button" class="swap-sheet-row" data-swap-id="${escapeHtml(String(sel.menu_item_id))}">
            <span>${escapeHtml(sel.item_name || "")}</span>
            <span class="swap-sheet-row-action">${icon("refresh")} Swap</span>
          </button>
        `).join("")}
      </div>
    `;
    openModal({
      id: modalId,
      title: `${icon("refresh")} Swap a Dish`,
      bodyHtml,
      footerHtml: `<button type="button" class="btn btn-secondary" data-close>Cancel</button>`,
    });
    const modalEl = document.getElementById(modalId);
    modalEl?.querySelectorAll("[data-swap-id]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const removed = removeSelectionById(btn.dataset.swapId);
        addSelectionFor(item);
        closeModal(modalId);
        updateCounts();
        renderCart();
        toast(`Swapped ${removed ? removed.item_name : "dish"} → ${item.name}`, "success");
      });
    });
  }

  // Unified tap handler for a dish card: toggles selection, or — if the
  // relevant bucket/replacement quota is already full — swaps instead of
  // just rejecting with a toast (limit 1 auto-swaps, limit >1 opens a picker).
  function handleDishTap(item) {
    const isAlreadySelected = d.menuSelections.some((m) => String(m.menu_item_id) === String(item.menu_item_id));

    if (isAlreadySelected) {
      removeSelectionById(item.menu_item_id);
      updateCounts();
      renderCart();
      return;
    }

    if (isFoodSet) {
      if (totalReplacementsNeeded > 0 && d.menuSelections.length >= totalReplacementsNeeded) {
        if (totalReplacementsNeeded === 1) {
          const removed = removeSelectionById(d.menuSelections[0].menu_item_id);
          addSelectionFor(item);
          updateCounts();
          renderCart();
          toast(`Swapped ${removed ? removed.item_name : "dish"} → ${item.name}`, "success");
        } else {
          openSwapSheet("Your replacement dishes", d.menuSelections.slice(), item);
        }
        return;
      }
      addSelectionFor(item);
      updateCounts();
      renderCart();
      return;
    }

    if (hasBuckets) {
      const b = bucketOfItem(item);
      if (!b) {
        toast("This dish isn't part of the package selection.", "info");
        return;
      }
      const limit = Number(b.limit) || 0;
      if (limit > 0 && countInBucket(b) >= limit) {
        const currentInBucket = d.menuSelections.filter((m) => bucketOfItem(m) === b);
        if (limit === 1) {
          const removed = removeSelectionById(currentInBucket[0].menu_item_id);
          addSelectionFor(item);
          updateCounts();
          renderCart();
          toast(`Swapped ${removed ? removed.item_name : "dish"} → ${item.name}`, "success");
        } else {
          openSwapSheet(b.name, currentInBucket, item);
        }
        return;
      }
    }

    addSelectionFor(item);
    updateCounts();
    renderCart();
  }

  const goNextStep = () => {
    if (isFoodSet && totalReplacementsNeeded > 0 && d.menuSelections.length < totalReplacementsNeeded) {
      const rem = totalReplacementsNeeded - d.menuSelections.length;
      toast(`Please select ${rem} more replacement dish${rem > 1 ? "es" : ""} to complete your Food Set before proceeding.`, "error");
      return;
    }
    wizard.step = 4;
    render();
  };

  const topNextBtn = card.querySelector("#sticky-next-btn-top");
  if (topNextBtn) topNextBtn.addEventListener("click", goNextStep);

  const allVisibleItems = visibleEntries.map(([, arr]) => arr).flat();
  const allItems = [...Object.values(menuGroupedCache).flat(), ...allVisibleItems];
  card.querySelectorAll(".select-card").forEach((el) => {
    const item = allItems.find((it) => String(it.menu_item_id) === el.dataset.itemId);
    if (!item) return;
    el.addEventListener("click", () => handleDishTap(item));
  });

  // Dish details viewer button
  card.querySelectorAll(".btn-view-dish-details").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const itemId = btn.dataset.dishDetails;
      const item = allItems.find((it) => String(it.menu_item_id) === String(itemId));
      if (!item) return;
      const isSelected = d.menuSelections.some((m) => m.menu_item_id === item.menu_item_id);
      openDishDetailsModal(item, isSelected, () => handleDishTap(item));
    });
  });
  updateCounts();

  footer(
    isFoodSet && totalReplacementsNeeded > 0
      ? (d.menuSelections.length < totalReplacementsNeeded
          ? `Select Replacements (${d.menuSelections.length}/${totalReplacementsNeeded})`
          : `Next Step: Event Add-ons (${d.menuSelections.length} Chosen)`)
      : (window.innerWidth < 640
          ? `Next: Add-ons (${d.menuSelections.length})`
          : `Next Step: Event Add-ons (${d.menuSelections.length} Chosen)`),
    goNextStep
  );
}

// ── Step 4: Add-ons & Extras (Upsell) ────────────────────────────────

function renderStepAddons(card) {
  const d = wizard.draft;
  card.innerHTML = `
    <h2 style="margin:0 0 8px; display:flex; align-items:center; gap:10px;">
      ${icon("plus")} Add-ons &amp; Extras
    </h2>
    <p style="color:var(--text-muted); margin:0 0 20px; font-size:14px;">
      Add popular equipment, lechon platters, beverage stations, or custom discounts.
    </p>

    <h3 style="font-size:16px; margin:0 0 12px;">Popular Event Add-ons</h3>
    <div style="display:flex; flex-direction:column; gap:10px; margin-bottom:24px;">
      ${UPSELLS.map((u, i) => `
        <div class="card card-elevated" style="display:flex; justify-content:space-between; align-items:center; padding:16px 20px;">
          <div>
            <div style="font-weight:700; font-size:15px; color:var(--text);">${escapeHtml(u.name)}</div>
            <div style="font-weight:700; color:var(--gold); font-size:14px;">${peso(u.price)}</div>
          </div>
          <button class="btn btn-secondary" data-upsell="${i}" style="padding:8px 16px;">
            ${icon("plus")} Add
          </button>
        </div>
      `).join("")}
    </div>

    <h3 style="font-size:16px; margin:0 0 12px;">Custom Charge or Discount</h3>
    <div class="grid-2">
      <div class="form-group">
        <label>Description</label>
        <input type="text" class="form-control" id="charge-desc" placeholder="e.g. Delivery fee or VIP Discount">
      </div>
      <div class="form-group">
        <label>Amount (Negative for Discount)</label>
        <input type="number" class="form-control" id="charge-amount" step="0.01" placeholder="₱ 0.00">
      </div>
    </div>
    <button class="btn btn-secondary" id="add-charge">
      ${icon("plus")} Add Custom Charge / Discount
    </button>

    <h3 style="font-size:16px; margin:24px 0 12px;">Applied Extras &amp; Charges</h3>
    <div id="charge-list"></div>
  `;

  function updateUpsellButtons() {
    card.querySelectorAll("[data-upsell]").forEach((btn) => {
      const idx = Number(btn.dataset.upsell);
      const u = UPSELLS[idx];
      if (!u) return;
      const isSelected = d.additionalCharges.some((c) => c.description === u.name);
      if (isSelected) {
        btn.className = "btn btn-danger-outline";
        btn.style.padding = "8px 16px";
        btn.style.fontWeight = "700";
        btn.innerHTML = `${icon("trash")} Remove`;
      } else {
        btn.className = "btn btn-secondary";
        btn.style.padding = "8px 16px";
        btn.style.fontWeight = "";
        btn.innerHTML = `${icon("plus")} Add`;
      }
    });
  }

  function renderChargeList() {
    const list = card.querySelector("#charge-list");
    list.innerHTML = d.additionalCharges.map((c, i) => `
      <div class="card card-elevated" style="display:flex; justify-content:space-between; align-items:center; padding:12px 18px; margin-bottom:8px;">
        <div>
          <span style="font-weight:700; font-size:14px; color:var(--text);">${escapeHtml(c.description)}</span>
          <div style="font-size:11px; color:var(--text-muted); text-transform:uppercase; margin-top:2px;">Event Add-on / Charge</div>
        </div>
        <div style="display:flex; align-items:center; gap:12px;">
          <span style="font-weight:800; color:var(--gold); font-size:14.5px;">${peso(c.amount)}</span>
          <button class="btn btn-ghost" data-remove="${i}" style="color:var(--danger); border-color:var(--danger); font-size:12px; padding:4px 10px; display:inline-flex; align-items:center; gap:4px;" title="Remove this add-on">
            ${icon("trash")} Remove
          </button>
        </div>
      </div>
    `).join("") || `<p style="color:var(--text-muted); padding:10px;">No additional charges applied. Tap "Add" above or enter a custom charge.</p>`;
    
    list.querySelectorAll("[data-remove]").forEach((el) => {
      el.addEventListener("click", () => {
        d.additionalCharges.splice(Number(el.dataset.remove), 1);
        renderChargeList();
        updateUpsellButtons();
        renderCart();
      });
    });
  }
  renderChargeList();
  updateUpsellButtons();

  window._updateStep4Addons = () => {
    renderChargeList();
    updateUpsellButtons();
  };

  card.querySelectorAll("[data-upsell]").forEach((el) => {
    el.addEventListener("click", () => {
      const u = UPSELLS[Number(el.dataset.upsell)];
      const existIdx = d.additionalCharges.findIndex((c) => c.description === u.name);
      if (existIdx !== -1) {
        d.additionalCharges.splice(existIdx, 1);
        toast(`Removed ${u.name}`, "info");
      } else {
        d.additionalCharges.push({ description: u.name, amount: u.price });
        toast(`Added ${u.name}`, "success");
      }
      renderChargeList();
      updateUpsellButtons();
      renderCart();
    });
  });

  card.querySelector("#add-charge").addEventListener("click", () => {
    const desc = card.querySelector("#charge-desc").value.trim();
    const amount = Number(card.querySelector("#charge-amount").value || 0);
    if (!desc) { toast("Enter a charge description.", "error"); return; }
    d.additionalCharges.push({ description: desc, amount });
    card.querySelector("#charge-desc").value = "";
    card.querySelector("#charge-amount").value = "";
    renderChargeList();
    updateUpsellButtons();
    renderCart();
  });

  footer("Next Step", () => { wizard.step = 5; render(); });
}

// ── Step 5: Billing & Payment ─────────────────────────────────────────

function renderStepBilling(card) {
  const d = wizard.draft;
  const total = grandTotal(d);
  card.innerHTML = `
    <h2 style="margin:0 0 8px; display:flex; align-items:center; gap:10px;">
      ${icon("fileText")} Billing &amp; Payment
    </h2>
    <p style="color:var(--text-muted); margin:0 0 20px; font-size:14px;">
      Set initial downpayment amount, choose the payment method, and write special notes.
    </p>

    <div class="card card-elevated" style="margin-bottom:20px; padding:20px;">
      <div style="display:flex; justify-content:space-between; font-size:14px; margin-bottom:6px;">
        <span style="color:var(--text-muted);">Package Base Total</span>
        <span style="font-weight:700;">${peso(d.package.baseTotal)}</span>
      </div>
      <div style="display:flex; justify-content:space-between; font-size:14px; margin-bottom:10px;">
        <span style="color:var(--text-muted);">Add-ons / Adjustments</span>
        <span style="font-weight:700; color:var(--gold);">${peso(chargesTotal(d))}</span>
      </div>
      <div style="display:flex; justify-content:space-between; font-size:18px; border-top:1.5px solid var(--border); padding-top:10px;">
        <span style="font-weight:700;">Total Amount</span>
        <span style="font-family:'Outfit',sans-serif; font-weight:800; color:var(--gold); font-size:24px;">${peso(total)}</span>
      </div>
    </div>

    <div style="display:flex; gap:10px; margin-bottom:14px;">
      <button class="btn btn-secondary" id="dp-50" style="flex:1;">50% Downpayment</button>
      <button class="btn btn-secondary" id="dp-full" style="flex:1;">100% Fully Paid</button>
    </div>
    
    <div class="form-group">
      <label>Down Payment Amount (₱)</label>
      <input type="number" class="form-control" id="dp-amount" step="0.01" value="${d.downPayment}">
    </div>
    <div class="form-group">
      <label>Payment Method</label>
      <select class="form-control" id="pay-method">
        ${["Cash", "GCash", "Maya", "Bank Transfer", "Check", "Other"].map((m) => `<option value="${m}" ${d.paymentMethod === m ? "selected" : ""}>${m}</option>`).join("")}
      </select>
    </div>
    <div class="form-group">
      <label>Special Instructions / Event Notes</label>
      <textarea class="form-control" id="notes" rows="3" placeholder="Theme, setup instructions, dietary restrictions…">${escapeHtml(d.notes)}</textarea>
    </div>
  `;

  const dpInput = card.querySelector("#dp-amount");
  dpInput.addEventListener("input", () => {
    d.downPayment = Number(dpInput.value || 0);
    renderCart();
  });
  card.querySelector("#dp-50").addEventListener("click", () => { 
    dpInput.value = (total * 0.5).toFixed(2); 
    d.downPayment = Number(dpInput.value);
    renderCart();
  });
  card.querySelector("#dp-full").addEventListener("click", () => { 
    dpInput.value = total.toFixed(2); 
    d.downPayment = Number(dpInput.value);
    renderCart();
  });

  footer("Review Order", () => {
    const dp = Number(dpInput.value || 0);
    if (dp > total) { toast("Down payment cannot exceed total.", "error"); return; }
    d.downPayment = dp;
    d.paymentMethod = card.querySelector("#pay-method").value;
    d.notes = card.querySelector("#notes").value;
    wizard.step = 6;
    render();
  });
}

// ── Step 6: Preview & Confirm ─────────────────────────────────────────

function renderStepPreview(card) {
  const d = wizard.draft;
  const total = grandTotal(d);
  const balance = Math.max(0, total - (d.downPayment || 0));
  card.innerHTML = `
    <h2 style="margin:0 0 8px; display:flex; align-items:center; gap:10px;">
      ${icon("checkCircle")} Final Order Confirmation
    </h2>
    <p style="color:var(--text-muted); margin:0 0 20px; font-size:14px;">
      Please review all order details before confirming the booking.
    </p>

    <div class="grid-2" style="margin-bottom:20px;">
      <div class="card card-elevated" style="padding:16px;">
        <div style="font-size:12px; color:var(--text-muted); text-transform:uppercase;">Customer</div>
        <div style="font-size:16px; font-weight:700; color:var(--text); margin-top:4px;">${escapeHtml(d.customer.name)}</div>
        <div style="font-size:13px; color:var(--text-muted);">${escapeHtml(d.customer.contact || "—")}</div>
      </div>
      <div class="card card-elevated" style="padding:16px;">
        <div style="font-size:12px; color:var(--text-muted); text-transform:uppercase;">Event Schedule</div>
        ${d.event.occasion ? `<div style="font-size:14px; font-weight:700; color:var(--accent); margin-top:2px;">🎉 ${escapeHtml(d.event.occasion)}</div>` : ""}
        <div style="font-size:16px; font-weight:700; color:var(--text); margin-top:4px;">${escapeHtml(d.event.date)} at ${escapeHtml(d.event.time)}</div>
        <div style="font-size:13px; color:var(--gold); font-weight:700;">${d.flowType === "food_set" ? setSelectionsTotalQty(d) : d.event.pax} ${d.flowType === "food_set" || isFoodSet(d.package.name) ? "Set(s)" : "Pax"} · ${escapeHtml(d.event.venue)}</div>
        ${d.event.pickupTime ? `<div style="font-size:12px; color:var(--text-muted); margin-top:4px;">Pickup: ${escapeHtml(d.event.pickupTime)}</div>` : ""}
        ${d.event.dropoffTime ? `<div style="font-size:12px; color:var(--text-muted);">Drop-off: ${escapeHtml(d.event.dropoffTime)}</div>` : ""}
      </div>
    </div>

    <div class="card card-elevated" style="padding:18px; margin-bottom:20px;">
      <div style="font-size:14px; font-weight:700; margin-bottom:6px;">${d.flowType === "food_set" ? "Food Set Selections" : d.flowType === "food_service" ? "Food & Services & Menu Selections" : "Package & Menu Selections"}</div>
      ${d.flowType === "food_set" ? `
        ${(d.setSelections || []).map((s) => `
          <div style="color:var(--gold); font-weight:700; font-size:15px; margin-bottom:4px;">${escapeHtml(s.name)} x${s.quantity} (${peso(s.unit_price)} / set)</div>
          <div style="font-size:12.5px; color:var(--text-muted); margin-bottom:8px; line-height:1.5;">
            <b>Dishes:</b> ${(s.dishes || []).map((dd) => escapeHtml(dd.name)).join(", ") || "None"}
          </div>
        `).join("") || `<p style="color:var(--text-muted); font-size:13px;">No sets selected.</p>`}
        ${d.menuSelections.length > 0 ? `
          <div style="border-top:1px dashed var(--border); padding-top:8px; margin-top:8px; font-size:13px; line-height:1.6;">
            <b>Replacements &amp; Menu:</b> ${d.menuSelections.map((m) => `${escapeHtml(m.item_name)} (${m.is_replacement ? 'Set Replacement · Included' : peso(m.price)})`).join(", ")}
          </div>
        ` : ""}
      ` : `
        <div style="color:var(--gold); font-weight:700; font-size:15px; margin-bottom:8px;">${escapeHtml(d.package.name || (d.flowType === "food_tray" ? "Food Tray (Custom Menu)" : "Package"))} ${d.package.pricePerPax ? `(${peso(d.package.pricePerPax)} / pax)` : ""}</div>
        <p style="color:var(--text-muted); font-size:13px; margin:0; line-height:1.6;">
          ${d.menuSelections.map((m) => escapeHtml(m.item_name)).join(", ") || "No specific dishes selected."}
        </p>
      `}
    </div>

    <div class="card" style="border:1.5px solid var(--accent); padding:20px; background:linear-gradient(135deg, rgba(225,29,72,0.1) 0%, var(--card) 100%);">
      <div style="display:flex; justify-content:space-between; font-size:15px; margin-bottom:6px;">
        <span>Grand Total</span>
        <span style="font-weight:700; color:var(--gold);">${peso(total)}</span>
      </div>
      <div style="display:flex; justify-content:space-between; font-size:15px; margin-bottom:8px;">
        <span>Down Payment (${d.paymentMethod})</span>
        <span style="font-weight:700; color:var(--success);">${peso(d.downPayment)}</span>
      </div>
      <div style="display:flex; justify-content:space-between; font-size:18px; border-top:1.5px solid var(--border); padding-top:10px;">
        <span style="font-weight:800;">Balance Due</span>
        <span style="font-family:'Outfit',sans-serif; font-size:22px; font-weight:800; color:var(--text);">${peso(balance)}</span>
      </div>
    </div>
  `;

  const footerEl = stepFooter();
  const wrap = footerEl || document.createElement("div");
  if (!footerEl) {
    wrap.style.cssText = "display:flex; justify-content:space-between; align-items:center; margin-top:28px; border-top:1.5px solid var(--border); padding-top:20px;";
    card.appendChild(wrap);
  }
  wrap.className = "wizard-step-footer";
  wrap.innerHTML = `
    <button class="btn btn-secondary" id="wiz-back">
      ${icon("arrowLeft")} Back
    </button>
    <button class="btn btn-primary btn-lg" id="confirm-order">
      ${icon("arrowRight")} Next: Terms &amp; Conditions
    </button>
  `;
  wrap.querySelector("#wiz-back").addEventListener("click", () => { wizard.step = 5; render(); });
  wrap.querySelector("#confirm-order").addEventListener("click", () => { wizard.step = 7; render(); });
}

// ── Step 7: Terms & Conditions ───────────────────────────────────────

function renderStepTerms(card) {
  const d = wizard.draft;

  (async () => {
    let terms;
    try {
      terms = await api.terms();
    } catch (err) {
      card.innerHTML = `<p style="color:var(--danger);">Failed to load Terms &amp; Conditions: ${escapeHtml(err.message)}</p>`;
      return;
    }

    const alreadyAccepted = !!d.termsAccepted;

    card.innerHTML = `
      <h2 style="margin:0 0 8px; display:flex; align-items:center; gap:10px;">
        ${icon("fileText")} ${escapeHtml(terms.title)}
      </h2>
      <p style="color:var(--text-muted); margin:0 0 20px; font-size:14px;">
        Please review our Terms &amp; Conditions before confirming this booking.
      </p>

      <div class="terms-text" id="terms-scroll-box" style="max-height:55vh; overflow-y:auto; -webkit-overflow-scrolling:touch; padding:18px 20px; border-radius:var(--radius);">${terms.html || escapeHtml(terms.text)}</div>
      <div style="margin-top:16px; background:var(--card-elevated); padding:16px 20px; border-radius:var(--radius-md); border:1.5px solid var(--border); box-shadow:var(--shadow-sm);">
        <label style="display:flex; align-items:center; gap:12px; cursor:pointer; font-weight:700; font-size:14px; color:var(--text);" id="terms-ack-label">
          <input type="checkbox" id="terms-ack" ${alreadyAccepted ? "" : "disabled"} ${alreadyAccepted ? "checked" : ""} style="width:22px; height:22px; accent-color:var(--accent); cursor:pointer;">
          <span>${escapeHtml(terms.acknowledgement_label)}</span>
        </label>
        <p id="scroll-hint" style="color:${alreadyAccepted ? "var(--success)" : "var(--gold)"}; font-size:12.5px; font-weight:600; margin:8px 0 0 34px; display:flex; align-items:center; gap:6px;">
          ${alreadyAccepted
            ? `${icon("checkCircle")} Agreement confirmed. You may proceed.`
            : `${icon("info")} Please scroll to the very bottom of the terms above to unlock the agreement checkbox.`}
        </p>
      </div>
    `;

    const scrollBox = card.querySelector("#terms-scroll-box");
    const ackBox = card.querySelector("#terms-ack");
    const hint = card.querySelector("#scroll-hint");

    const footerEl = stepFooter();
    const wrap = footerEl || document.createElement("div");
    if (!footerEl) {
      wrap.style.cssText = "display:flex; justify-content:space-between; align-items:center; margin-top:28px; border-top:1.5px solid var(--border); padding-top:20px;";
      card.appendChild(wrap);
    }
    wrap.className = "wizard-step-footer";
    wrap.innerHTML = `
      <button class="btn btn-secondary" id="wiz-back">
        ${icon("arrowLeft")} Back
      </button>
      <button class="btn btn-primary btn-lg" id="terms-agree-btn" ${alreadyAccepted ? "" : "disabled"}>
        ${icon("check")} I Agree — Continue
      </button>
    `;
    wrap.querySelector("#wiz-back").addEventListener("click", () => { wizard.step = 6; render(); });
    const agreeBtn = wrap.querySelector("#terms-agree-btn");

    const checkScrolledToBottom = () => {
      if (!scrollBox || !ackBox) return;
      const isAtBottom = scrollBox.scrollHeight - scrollBox.scrollTop <= scrollBox.clientHeight + 40;
      if (isAtBottom && ackBox.disabled) {
        ackBox.disabled = false;
        hint.style.color = "var(--success)";
        hint.innerHTML = `${icon("checkCircle")} Terms fully reviewed! You may now check the box above to proceed.`;
        toast("Terms reviewed! Check the box to continue.", "success");
      }
    };

    scrollBox?.addEventListener("scroll", checkScrolledToBottom);
    setTimeout(checkScrolledToBottom, 400);

    ackBox?.addEventListener("change", () => {
      agreeBtn.disabled = !ackBox.checked;
      if (ackBox.checked) {
        hint.innerHTML = `<span style="color:var(--success); font-weight:700;">${icon("checkCircle")} Agreement confirmed. Click below to continue!</span>`;
      } else {
        hint.innerHTML = `${icon("checkCircle")} Terms fully reviewed! You may now check the box above to proceed.`;
      }
    });

    agreeBtn?.addEventListener("click", () => {
      d.termsAccepted = true;
      d.termsVersion = terms.version;
      wizard.step = 8;
      render();
    });
  })();
}

// ── Step 8: Survey & Confirm ─────────────────────────────────────────

function renderStepSurvey(card) {
  const d = wizard.draft;
  if (!Array.isArray(d.surveySources)) d.surveySources = [];

  card.innerHTML = `
    <h2 style="margin:0 0 8px; display:flex; align-items:center; gap:10px;">
      ${icon("checkCircle")} One last thing — how did you hear about us?
    </h2>
    <p style="color:var(--text-muted); margin:0 0 20px; font-size:14px;">
      Select all that apply (optional)
    </p>

    <div style="display:flex; flex-direction:column; gap:10px;">
      ${SURVEY_OPTIONS.map((opt) => `
        <label class="card card-elevated" style="display:flex; align-items:flex-start; gap:12px; padding:14px 16px; cursor:pointer;">
          <input type="checkbox" class="survey-opt-check" data-value="${escapeHtml(opt.value)}" ${d.surveySources.includes(opt.value) ? "checked" : ""} style="width:20px; height:20px; min-width:20px; margin-top:2px; accent-color:var(--accent); cursor:pointer;">
          <span style="font-size:14px; line-height:1.4;">${escapeHtml(opt.label)}</span>
        </label>
      `).join("")}
    </div>
  `;

  card.querySelectorAll(".survey-opt-check").forEach((chk) => {
    chk.addEventListener("change", () => {
      const val = chk.dataset.value;
      if (chk.checked) {
        if (!d.surveySources.includes(val)) d.surveySources.push(val);
      } else {
        d.surveySources = d.surveySources.filter((v) => v !== val);
      }
    });
  });

  const footerEl = stepFooter();
  const wrap = footerEl || document.createElement("div");
  if (!footerEl) {
    wrap.style.cssText = "display:flex; justify-content:space-between; align-items:center; margin-top:28px; border-top:1.5px solid var(--border); padding-top:20px;";
    card.appendChild(wrap);
  }
  wrap.className = "wizard-step-footer";
  wrap.innerHTML = `
    <button class="btn btn-secondary" id="wiz-back">
      ${icon("arrowLeft")} Back
    </button>
    <button class="btn btn-primary btn-lg" id="confirm-order">
      ${icon("check")} Confirm &amp; Save Booking
    </button>
  `;
  wrap.querySelector("#wiz-back").addEventListener("click", () => { wizard.step = 7; render(); });
  wrap.querySelector("#confirm-order").addEventListener("click", () => {
    if (!d.termsAccepted) {
      toast("Please review and accept the Terms & Conditions first.", "error");
      wizard.step = 7;
      render();
      return;
    }
    openBookingConfirmationDrawer(card);
  });
}

function openBookingConfirmationDrawer(card) {
  const d = wizard.draft;
  const confirmModalId = "booking-confirm-drawer";
  const finalGrandTotal = grandTotal(d);
    const balanceDue = Math.max(0, finalGrandTotal - Number(d.downPayment || 0));

    openModal({
      id: confirmModalId,
      title: `${icon("checkCircle")} Final Booking Confirmation`,
      bodyHtml: `
        <div style="display:flex; flex-direction:column; gap:16px;">
          <div style="text-align:center; padding:6px 0 2px;">
            <div style="width:54px; height:54px; border-radius:50%; background:rgba(225, 29, 72, 0.12); color:var(--accent); display:inline-flex; align-items:center; justify-content:center; margin-bottom:10px;">
              ${icon("calendar")}
            </div>
            <h3 style="margin:0 0 4px; font-size:19px;">Please Verify Your Event Details</h3>
            <p style="color:var(--text-muted); font-size:13px; margin:0;">Confirm that all client and event information is correct before placing.</p>
          </div>

          <div class="card card-elevated" style="padding:16px;">
            <div style="font-size:11.5px; font-weight:700; color:var(--text-muted); text-transform:uppercase; margin-bottom:8px; border-bottom:1px solid var(--border); padding-bottom:6px; letter-spacing:0.04em;">
              Client &amp; Event Schedule
            </div>
            <div style="display:flex; justify-content:space-between; margin-bottom:6px; font-size:13px;">
              <span style="color:var(--text-muted);">Customer</span>
              <span style="font-weight:700;">${escapeHtml(d.customer.name)}</span>
            </div>
            <div style="display:flex; justify-content:space-between; margin-bottom:6px; font-size:13px;">
              <span style="color:var(--text-muted);">Phone Number</span>
              <span>${escapeHtml(d.customer.contact || "—")}</span>
            </div>
            <div style="display:flex; justify-content:space-between; margin-bottom:6px; font-size:13px;">
              <span style="color:var(--text-muted);">Event Date &amp; Time</span>
              <span style="font-weight:700;">${escapeHtml(d.event.date)} · ${escapeHtml(d.event.time || "18:00")}</span>
            </div>
            <div style="display:flex; justify-content:space-between; font-size:13px;">
              <span style="color:var(--text-muted);">Venue</span>
              <span style="text-align:right; max-width:60%; font-weight:600;">${escapeHtml(d.event.venue)}</span>
            </div>
          </div>

          <div class="card card-elevated" style="padding:16px;">
            <div style="font-size:11.5px; font-weight:700; color:var(--text-muted); text-transform:uppercase; margin-bottom:8px; border-bottom:1px solid var(--border); padding-bottom:6px; letter-spacing:0.04em;">
              Catering Package &amp; Payment Summary
            </div>
            <div style="display:flex; justify-content:space-between; margin-bottom:6px; font-size:13px;">
              <span style="color:var(--text-muted);">Package</span>
              <span style="font-weight:700;">${escapeHtml(d.package.name || "Custom Package")} (${d.event.pax} ${isFoodSet(d.package.name) ? "Set(s)" : "Pax"})</span>
            </div>
            <div style="display:flex; justify-content:space-between; margin-bottom:6px; font-size:13px;">
              <span style="color:var(--text-muted);">Selected Dishes</span>
              <span>${d.menuSelections.length} dishes chosen</span>
            </div>
            <div style="display:flex; justify-content:space-between; margin-bottom:6px; font-size:13px;">
              <span style="color:var(--text-muted);">Grand Total</span>
              <span style="font-weight:800; font-size:16px; color:var(--gold);">${peso(finalGrandTotal)}</span>
            </div>
            <div style="display:flex; justify-content:space-between; margin-bottom:6px; font-size:13px;">
              <span style="color:var(--text-muted);">Down Payment</span>
              <span style="font-weight:700; color:var(--success);">${peso(d.downPayment)} (${escapeHtml(d.paymentMethod)})</span>
            </div>
            <div style="display:flex; justify-content:space-between; font-size:13px;">
              <span style="color:var(--text-muted);">Remaining Balance</span>
              <span style="font-weight:700; color:${balanceDue > 0 ? "var(--danger)" : "var(--success)"};">${peso(balanceDue)}</span>
            </div>
          </div>
        </div>
      `,
      footerHtml: `
        <button class="btn btn-secondary" data-close>${icon("arrowLeft")} Review &amp; Edit</button>
        <button class="btn btn-primary" id="btn-final-confirm-order">${icon("checkCircle")} Yes, Confirm Booking!</button>
      `,
    });

    const confirmModal = document.getElementById(confirmModalId);
    confirmModal.querySelector("#btn-final-confirm-order").addEventListener("click", async () => {
      const finalBtn = confirmModal.querySelector("#btn-final-confirm-order");
      finalBtn.disabled = true;
      finalBtn.innerHTML = `${icon("refresh")} Saving Booking…`;
      try {
        const payload = {
          customer_id: d.customer.id,
          customer_name: d.customer.name,
          contact: d.customer.contact,
          email: d.customer.email,
          address: d.customer.address,
          event_date: d.event.date,
          event_time: d.event.time,
          event_end_time: d.event.endTime || null,
          pickup_time: d.event.pickupTime || "",
          dropoff_time: d.event.dropoffTime || "",
          venue: d.event.venue,
          occasion: d.event.occasion,
          pax: d.event.pax,
          num_sets: d.flowType === "food_set" ? setSelectionsTotalQty(d) : Number(d.event.numSets || 0),
          motif: d.event.motif || "Standard",
          menu_type: d.flowType || "package",
          package_id: d.package.id,
          base_total: grandTotal(d) - chargesTotal(d),
          menu_selections: d.menuSelections,
          sets: d.flowType === "food_set" ? (d.setSelections || []).map((s) => {
            const kept = (s.dishes || []).map((dd) => ({ ...dd }));
            const reps = (d.menuSelections || []).filter((m) => m.is_replacement).map((m) => ({
              name: m.item_name,
              category: m.category || "Main Dish",
              price: 0,
              quantity: 1,
              is_replacement: true,
            }));
            return { ...s, dishes: [...kept, ...reps] };
          }) : (d.setSelections || []),
          additional_charges: d.additionalCharges,
          down_payment: d.downPayment,
          payment_method: d.paymentMethod,
          notes: d.notes,
          terms_version: d.termsVersion,
          survey_source: JSON.stringify(d.surveySources || []),
        };
        lastCreatedOrder = await api.placeOrder(payload);
        closeModal(confirmModalId);
        if (lastCreatedOrder && lastCreatedOrder._synced) {
          toast("Booking successfully created and synced to the central server!", "success");
        } else {
          toast("Booking saved on this tablet - will sync automatically once connected to the central server.", "warning");
        }
        renderReceipt(card);
      } catch (err) {
        toast("Failed to place order: " + err.message, "error");
        finalBtn.disabled = false;
        finalBtn.innerHTML = `${icon("checkCircle")} Yes, Confirm Booking!`;
      }
    });
}

function renderReceipt(card) {
  const o = lastCreatedOrder;
  card.innerHTML = `
    <div style="text-align:center; padding:10px 0 20px;">
      <div id="receipt-success-lottie" style="width:130px; height:130px; margin:0 auto 12px; display:flex; align-items:center; justify-content:center;"></div>
      <h2 style="margin:0 0 8px; font-size:26px;">Thank You for Choosing Jayraldine's!</h2>
      <p style="color:var(--text-muted); font-size:14.5px; line-height:1.5; margin:0 0 24px; max-width:480px; margin-left:auto; margin-right:auto;">
        Your catering booking has been successfully placed. We are thrilled and honored to serve your special event!
      </p>
    </div>

    <div class="card card-elevated" style="padding:22px; margin-bottom:24px;">
      <div style="display:flex; justify-content:space-between; margin-bottom:10px;">
        <span style="color:var(--text-muted);">Booking Reference</span>
        <span style="font-weight:800; font-size:18px; color:var(--gold);">${escapeHtml(o.booking_ref)}</span>
      </div>
      <div style="display:flex; justify-content:space-between; margin-bottom:8px;">
        <span style="color:var(--text-muted);">Total Order Amount</span>
        <span style="font-weight:700;">${peso(o.total)}</span>
      </div>
      <div style="display:flex; justify-content:space-between; margin-bottom:8px;">
        <span style="color:var(--text-muted);">Down Payment Received</span>
        <span style="font-weight:700; color:var(--success);">${peso(o.paid)}</span>
      </div>
      <div style="display:flex; justify-content:space-between; margin-bottom:12px;">
        <span style="color:var(--text-muted);">Balance Due</span>
        <span style="font-weight:700;">${peso(o.balance)}</span>
      </div>
      <div style="display:flex; justify-content:space-between; border-top:1.5px solid var(--border); padding-top:12px;">
        <span style="color:var(--text-muted);">Payment Status</span>
        <span>${statusPill(o.status)}</span>
      </div>
    </div>

    <div style="display:flex; gap:12px;">
      <button class="btn btn-secondary btn-block" id="print-receipt">
        ${icon("download")} Download PDF Receipt
      </button>
      <button class="btn btn-primary btn-block" id="done-btn">
        ${icon("home")} Return to Home
      </button>
    </div>
  `;
  const cart = document.getElementById("wizard-cart");
  if (cart) cart.innerHTML = "";
  const footerEl = stepFooter();
  if (footerEl) footerEl.innerHTML = "";

  card.querySelector("#print-receipt").addEventListener("click", () => {
    api.downloadReceipt(o.booking_id);
  });
  card.querySelector("#done-btn").addEventListener("click", () => {
    const doneBtn = card.querySelector("#done-btn");
    doneBtn.disabled = true;
    doneBtn.innerHTML = `${icon("refresh")} Returning…`;
    wizard.reset();
    document.body.classList.remove("wizard-mode");
    window.dispatchEvent(new CustomEvent("kiosk:home", {
      detail: { transition: true, message: "Thank you for booking! Resetting kiosk for the next guest…" }
    }));
  });

  const successLottie = card.querySelector("#receipt-success-lottie");
  if (successLottie) {
    mountLottie(successLottie, "booking-success", { loop: false, autoplay: true });
  }
}

async function openPackageDetailsModal(p, selectCallback) {
  const modalId = "pkg-details-modal";
  let pkgItems = [];
  let pkgBuckets = [];
  try {
    pkgItems = await api.getPackageItems(p.id) || [];
  } catch (_) {}
  try {
    pkgBuckets = await api.getPackageBuckets(p.id) || [];
  } catch (_) {}

  // Group items by bucket or category
  let menuInclusionsHtml = "";
  if (pkgItems && pkgItems.length > 0) {
    if (pkgBuckets && pkgBuckets.length > 0) {
      const bucketById = (id) => pkgBuckets.find((b) => Number(b.id) === Number(id));
      const catBucket = {};
      for (const b of pkgBuckets) {
        for (const c of (b.categories || [])) {
          catBucket[String(c).toLowerCase().trim()] = b;
        }
      }
      const bucketOf = (item) => {
        const bId = item.bucket_id ?? item.pi_bucket_id;
        if (bId !== undefined && bId !== null) {
          const found = bucketById(bId);
          if (found) return found;
        }
        return catBucket[String(item.category || "").toLowerCase().trim()] || null;
      };

      const bucketSections = pkgBuckets.map((bucket) => {
        const dishes = pkgItems.filter((it) => bucketOf(it) === bucket);
        if (!dishes.length) return "";
        return `
          <div style="margin-bottom:12px; background:var(--card); padding:12px 14px; border-radius:var(--radius-sm); border:1px solid var(--border);">
            <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:8px;">
              <span style="font-weight:800; font-size:13px; color:var(--text);">${escapeHtml(bucket.name)}</span>
              ${bucket.limit ? `<span class="pill pill-partial" style="font-size:10.5px;">Choose up to ${bucket.limit}</span>` : ""}
            </div>
            <div style="display:grid; grid-template-columns:repeat(auto-fill, minmax(180px, 1fr)); gap:6px;">
              ${dishes.map((d) => `
                <div style="font-size:12px; color:var(--text); display:flex; align-items:center; gap:6px; background:var(--input-bg); padding:6px 10px; border-radius:6px;">
                  <span style="color:var(--success); font-weight:800;">${icon("check")}</span> ${escapeHtml(d.name || d.item_name)}
                </div>
              `).join("")}
            </div>
          </div>
        `;
      }).filter(Boolean).join("");

      const unassigned = pkgItems.filter((it) => !bucketOf(it));
      const unassignedHtml = unassigned.length ? `
        <div style="margin-bottom:12px; background:var(--card); padding:12px 14px; border-radius:var(--radius-sm); border:1px solid var(--border);">
          <div style="font-weight:800; font-size:13px; color:var(--text); margin-bottom:8px;">Additional Inclusions</div>
          <div style="display:grid; grid-template-columns:repeat(auto-fill, minmax(180px, 1fr)); gap:6px;">
            ${unassigned.map((d) => `
              <div style="font-size:12px; color:var(--text); display:flex; align-items:center; gap:6px; background:var(--input-bg); padding:6px 10px; border-radius:6px;">
                <span style="color:var(--success); font-weight:800;">${icon("check")}</span> ${escapeHtml(d.name || d.item_name)}
              </div>
            `).join("")}
          </div>
        </div>
      ` : "";

      menuInclusionsHtml = `
        <div>
          <h4 style="font-size:13px; text-transform:uppercase; color:var(--text-muted); margin:0 0 8px; letter-spacing:0.04em;">Included Menu Types &amp; Dishes (${pkgItems.length} Dishes)</h4>
          ${bucketSections}
          ${unassignedHtml}
        </div>
      `;
    } else {
      const catMap = {};
      pkgItems.forEach((d) => {
        const c = d.category || "Main Course";
        if (!catMap[c]) catMap[c] = [];
        catMap[c].push(d);
      });
      menuInclusionsHtml = `
        <div>
          <h4 style="font-size:13px; text-transform:uppercase; color:var(--text-muted); margin:0 0 8px; letter-spacing:0.04em;">Included Dishes (${pkgItems.length} Dishes)</h4>
          ${Object.entries(catMap).map(([cat, dishes]) => `
            <div style="margin-bottom:10px; background:var(--card); padding:10px 14px; border-radius:var(--radius-sm); border:1px solid var(--border);">
              <div style="font-weight:800; font-size:12.5px; color:var(--text); margin-bottom:6px;">${escapeHtml(cat)}</div>
              <div style="display:grid; grid-template-columns:repeat(auto-fill, minmax(180px, 1fr)); gap:6px;">
                ${dishes.map((d) => `
                  <div style="font-size:12px; color:var(--text); display:flex; align-items:center; gap:6px; background:var(--input-bg); padding:6px 10px; border-radius:6px;">
                    <span style="color:var(--success); font-weight:800;">${icon("check")}</span> ${escapeHtml(d.name || d.item_name)}
                  </div>
                `).join("")}
              </div>
            </div>
          `).join("")}
        </div>
      `;
    }
  }

  openModal({
    id: modalId,
    title: `${icon("package")} ${escapeHtml(p.name)} Inclusions &amp; Details`,
    bodyHtml: `
      <div style="display:flex; flex-direction:column; gap:16px;">
        <div style="width:100%; height:190px; border-radius:var(--radius); overflow:hidden; background:var(--input-bg); border:1.5px solid var(--border); display:flex; align-items:center; justify-content:center;">
          ${p.image ? `<img src="${p.image}" alt="${escapeHtml(p.name)}" style="width:100%; height:100%; object-fit:cover;">` : `
            <div style="display:flex; flex-direction:column; align-items:center; gap:8px; color:var(--text-muted);">
              ${icon("package")}
              <span style="font-size:14px; font-weight:700;">${escapeHtml(p.name)}</span>
            </div>
          `}
        </div>

        <div style="display:flex; justify-content:space-between; align-items:center; background:var(--card-elevated); padding:14px 18px; border-radius:var(--radius); border:1.5px solid var(--border);">
          <div>
            <div style="font-size:11px; color:var(--text-muted); text-transform:uppercase; font-weight:700; letter-spacing:0.04em;">Price Rate ${p.is_food_service ? '<span class="pill" style="background:#06B6D4; color:#fff; font-size:10px; font-weight:700; padding:2px 7px; border-radius:10px; margin-left:6px;">Food &amp; Services</span>' : ""}</div>
            <div style="font-family:'Outfit',sans-serif; font-size:24px; font-weight:800; color:var(--gold);">${peso(p.price_per_pax)}<span style="font-size:13px; font-weight:600; color:var(--text-muted); font-family:inherit;"> / ${p.is_set || isFoodSet(p.name) ? "set" : "pax"}</span></div>
          </div>
          <div style="text-align:right;">
            <div style="font-size:11px; color:var(--text-muted); text-transform:uppercase; font-weight:700; letter-spacing:0.04em;">${p.is_set || isFoodSet(p.name) ? "Minimum Sets" : "Minimum Pax"}</div>
            <div style="font-size:17px; font-weight:800; color:var(--text);">${p.min_pax} ${p.is_set || isFoodSet(p.name) ? "Set(s)" : "Pax"}</div>
          </div>
        </div>

        <div>
          <h4 style="font-size:13px; text-transform:uppercase; color:var(--text-muted); margin:0 0 6px; letter-spacing:0.04em;">Package Summary</h4>
          <p style="font-size:13.5px; line-height:1.6; color:var(--text); margin:0; background:var(--input-bg); padding:12px 16px; border-radius:var(--radius-sm); border:1px solid var(--border);">
            ${escapeHtml(p.description || "Full-service buffet catering package with dining setup, quality food chafers, tableware and dedicated service staff.")}
          </p>
        </div>

        ${menuInclusionsHtml}
      </div>
    `,
    footerHtml: `
      <button class="btn btn-secondary" data-close>Close</button>
      <button class="btn btn-primary" id="modal-select-pkg">${icon("checkCircle")} Select This Package</button>
    `,
  });

  const modal = document.getElementById(modalId);
  modal.querySelector("#modal-select-pkg").addEventListener("click", () => {
    selectCallback(p);
    closeModal(modalId);
    toast(`Selected ${p.name}!`, "success");
  });
}

function openDishDetailsModal(it, isSelected, toggleCallback) {
  const modalId = "dish-details-modal";
  let currentlySelected = isSelected;

  openModal({
    id: modalId,
    title: `${icon("utensils")} ${escapeHtml(it.name)}`,
    bodyHtml: `
      <div style="display:flex; flex-direction:column; gap:16px;">
        <div style="width:100%; height:220px; border-radius:var(--radius); overflow:hidden; background:var(--input-bg); border:1.5px solid var(--border); display:flex; align-items:center; justify-content:center;">
          ${it.image ? `<img src="${it.image}" alt="${escapeHtml(it.name)}" style="width:100%; height:100%; object-fit:cover;">` : `
            <div style="display:flex; flex-direction:column; align-items:center; gap:8px; color:var(--text-muted);">
              ${icon("utensils")}
              <span style="font-size:14px; font-weight:700;">${escapeHtml(it.name)}</span>
            </div>
          `}
        </div>

        <div style="display:flex; justify-content:space-between; align-items:center; background:var(--card-elevated); padding:14px 18px; border-radius:var(--radius); border:1.5px solid var(--border);">
          <div>
            <div style="font-size:11px; color:var(--text-muted); text-transform:uppercase; font-weight:700; letter-spacing:0.04em;">Category</div>
            <div style="font-size:18px; font-weight:800; color:var(--text);">${escapeHtml(it.category || "Main Entree")}</div>
          </div>
          <div style="text-align:right;">
            <div style="font-size:11px; color:var(--text-muted); text-transform:uppercase; font-weight:700; letter-spacing:0.04em;">Price Status</div>
            <div style="font-family:'Outfit',sans-serif; font-size:20px; font-weight:800; color:${it.price ? "var(--gold)" : "var(--success)"};">
              ${it.price ? `+ ${peso(it.price)}` : "Buffet Included"}
            </div>
          </div>
        </div>

        <div>
          <h4 style="font-size:13px; text-transform:uppercase; color:var(--text-muted); margin:0 0 6px; letter-spacing:0.04em;">Dish Description &amp; Preparation</h4>
          <p style="font-size:14px; line-height:1.6; color:var(--text); margin:0; background:var(--input-bg); padding:14px 16px; border-radius:var(--radius-sm); border:1px solid var(--border);">
            ${escapeHtml(it.description || "Prepared fresh with premium ingredients seasoned to culinary perfection by Jayraldine's kitchen team.")}
          </p>
        </div>
      </div>
    `,
    footerHtml: `
      <button class="btn btn-secondary" data-close>Close</button>
      <button class="btn ${currentlySelected ? "btn-danger" : "btn-primary"}" id="modal-dish-toggle-btn">
        ${currentlySelected ? `${icon("trash")} Remove Dish` : `${icon("plus")} Select This Dish`}
      </button>
    `,
  });

  const modal = document.getElementById(modalId);
  const toggleBtn = modal.querySelector("#modal-dish-toggle-btn");
  toggleBtn.addEventListener("click", () => {
    toggleCallback();
    currentlySelected = !currentlySelected;
    toggleBtn.className = `btn ${currentlySelected ? "btn-danger" : "btn-primary"}`;
    toggleBtn.innerHTML = currentlySelected ? `${icon("trash")} Remove Dish` : `${icon("plus")} Select This Dish`;
    toast(currentlySelected ? "Dish added to order!" : "Dish removed from order.", "info");
  });
}

export function openLightCalendarModal(onSelectDate, opts = {}) {
  const modalId = "light-calendar-modal";
  const viewOnly = Boolean(opts.viewOnly || !onSelectDate);
  const now = new Date();
  let viewYear = now.getFullYear();
  let viewMonth = now.getMonth(); // 0-indexed
  let selectedDate = wizard.draft?.event?.date || "";

  openModal({
    id: modalId,
    title: viewOnly ? `${icon("calendar")} Event Calendar` : `${icon("calendar")} Event Scheduling Calendar`,
    large: true,
    bodyHtml: `<div id="calendar-modal-content"></div>`,
    footerHtml: `<button class="btn btn-secondary" data-close>Close</button>`,
  });

  const modal = document.getElementById(modalId);
  const container = modal.querySelector("#calendar-modal-content");

  async function renderMonth() {
    container.innerHTML = `<div style="text-align:center; padding:32px; color:var(--text-muted); font-size:13.5px;">Loading event schedules…</div>`;
    const bookings = await api.getMonthBookings(viewYear, viewMonth + 1).catch(() => []);
    const dateSchedules = {};
    for (const b of (bookings || [])) {
      const dStr = b.date || b.bk_event_date;
      if (dStr) {
        if (!dateSchedules[dStr]) dateSchedules[dStr] = [];
        dateSchedules[dStr].push({
          id: b.id || b.bk_id,
          ref: b.ref || b.bk_booking_ref,
          time: b.time || (b.bk_event_time ? (repo.formatEventTime ? repo.formatEventTime(b.bk_event_time) : b.bk_event_time) : "Time TBD"),
          endTime: b.endTime || (b.bk_event_end_time ? (repo.formatEventTime ? repo.formatEventTime(b.bk_event_end_time) : b.bk_event_end_time) : ""),
          occasion: b.occasion || b.bk_occasion || "Event",
          status: b.status || b.bk_status || "Booked",
          venue: b.venue || b.bk_venue || "",
          pax: Number(b.pax || b.bk_pax || 0),
          customer: b.customer || b.bk_customer_name || ""
        });
      }
    }

    const monthNames = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
    const firstDay = new Date(viewYear, viewMonth, 1).getDay();
    const daysInMonth = new Date(viewYear, viewMonth + 1, 0).getDate();

    // Compute today string for highlighting (#8 fix)
    const todayPad = (n) => String(n).padStart(2, "0");
    const todayStr = `${now.getFullYear()}-${todayPad(now.getMonth()+1)}-${todayPad(now.getDate())}`;

    let daysHtml = "";
    for (let i = 0; i < firstDay; i++) {
      daysHtml += `<div style="padding:8px;"></div>`;
    }
    for (let day = 1; day <= daysInMonth; day++) {
      const pad = (n) => String(n).padStart(2, "0");
      const dStr = `${viewYear}-${pad(viewMonth + 1)}-${pad(day)}`;
      const scheds = dateSchedules[dStr] || [];
      const cnt = scheds.length;
      const isSelected = selectedDate === dStr;
      const isToday = dStr === todayStr;

      // Priority: selected > today > has-booking > default
      let cellBorder, cellBg, dayNumColor;
      if (isSelected) {
        cellBorder = "2px solid var(--accent)";
        cellBg = "rgba(225,29,72,0.14)";
        dayNumColor = "var(--accent)";
      } else if (isToday) {
        cellBorder = "2.5px solid #10B981";
        cellBg = "rgba(16,185,129,0.12)";
        dayNumColor = "#10B981";
      } else if (cnt > 0) {
        cellBorder = "1.5px solid rgba(245,158,11,0.55)";
        cellBg = "rgba(245,158,11,0.12)";
        dayNumColor = "#D97706";
      } else {
        cellBorder = "1.5px solid var(--border)";
        cellBg = "var(--input-bg)";
        dayNumColor = "var(--text)";
      }

      const todayBadge = isToday ? `<span style="font-size:8px; font-weight:800; color:#10B981; background:rgba(16,185,129,0.18); border-radius:4px; padding:1px 4px; margin-top:1px; display:inline-block;">Today</span>` : "";

      daysHtml += `
        <div class="cal-day-cell" data-date="${dStr}" data-today="${isToday ? '1' : '0'}" style="padding:8px 4px; border:${cellBorder}; border-radius:8px; text-align:center; cursor:pointer; background:${cellBg}; transition:all 0.15s; user-select:none; display:flex; flex-direction:column; justify-content:space-between; min-height:58px;">
          <div style="font-weight:800; font-size:14px; color:${dayNumColor};">${day}</div>
          ${todayBadge}
          ${cnt > 0 
            ? `<span style="font-size:9px; font-weight:800; padding:2px 4px; border-radius:6px; background:#D97706; color:#fff; display:inline-block; margin-top:2px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;" title="${escapeHtml(scheds.map(s => `${s.time}: ${s.occasion}`).join(' | '))}">${cnt === 1 && scheds[0].time && scheds[0].time !== "Time TBD" ? escapeHtml(scheds[0].time) : `${cnt} Sched${cnt > 1 ? "s" : ""}`}</span>` 
            : `<span style="font-size:9px; color:var(--text-muted); opacity:0.75;">${isToday ? "" : "Available"}</span>`
          }
        </div>
      `;
    }


    container.innerHTML = `
      <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:14px;">
        <button type="button" class="btn btn-ghost" id="cal-prev-month" style="font-size:13px; padding:6px 14px; font-weight:700; display:inline-flex; align-items:center; gap:4px;">
          ${icon("chevronLeft")} Prev
        </button>
        <h3 style="margin:0; font-size:16px; font-weight:800; color:var(--text);">${monthNames[viewMonth]} ${viewYear}</h3>
        <button type="button" class="btn btn-ghost" id="cal-next-month" style="font-size:13px; padding:6px 14px; font-weight:700; display:inline-flex; align-items:center; gap:4px;">
          Next ${icon("chevronRight")}
        </button>
      </div>

      <!-- Schedule Legend -->
      <div style="display:flex; align-items:center; justify-content:center; gap:16px; font-size:11.5px; color:var(--text-muted); margin-bottom:10px;">
        <span style="display:inline-flex; align-items:center; gap:6px;">
          <span style="display:inline-block; width:10px; height:10px; border-radius:3px; background:rgba(245,158,11,0.5); border:1px solid #D97706;"></span>
          Has Booked Schedule
        </span>
        <span style="display:inline-flex; align-items:center; gap:6px;">
          <span style="display:inline-block; width:10px; height:10px; border-radius:3px; background:rgba(16,185,129,0.18); border:2px solid #10B981;"></span>
          Today
        </span>
        <span style="display:inline-flex; align-items:center; gap:6px;">
          <span style="display:inline-block; width:10px; height:10px; border-radius:3px; background:var(--input-bg); border:1px solid var(--border);"></span>
          Open / Available
        </span>
      </div>

      <div style="display:grid; grid-template-columns:repeat(7, 1fr); gap:6px; font-weight:700; font-size:11.5px; text-align:center; color:var(--text-muted); margin-bottom:6px;">
        <div>Sun</div><div>Mon</div><div>Tue</div><div>Wed</div><div>Thu</div><div>Fri</div><div>Sat</div>
      </div>
      <div style="display:grid; grid-template-columns:repeat(7, 1fr); gap:6px;" id="cal-grid-days">
        ${daysHtml}
      </div>

      <!-- Interactive Selected Date & Schedule Info Card -->
      <div id="cal-preview-box" style="margin-top:12px;"></div>
    `;

    function updateSelectionView(dateStr) {
      selectedDate = dateStr;
      container.querySelectorAll(".cal-day-cell").forEach((c) => {
        const isThis = c.dataset.date === selectedDate;
        const isTodayCell = c.dataset.today === "1";
        const cellCnt = (dateSchedules[c.dataset.date] || []).length;
        // Priority: selected > today > has-booking > default
        if (isThis) {
          c.style.border = "2px solid var(--accent)";
          c.style.background = "rgba(225,29,72,0.14)";
        } else if (isTodayCell) {
          c.style.border = "2.5px solid #10B981";
          c.style.background = "rgba(16,185,129,0.12)";
        } else if (cellCnt > 0) {
          c.style.border = "1.5px solid rgba(245,158,11,0.55)";
          c.style.background = "rgba(245,158,11,0.12)";
        } else {
          c.style.border = "1.5px solid var(--border)";
          c.style.background = "var(--input-bg)";
        }
      });

      const previewBox = container.querySelector("#cal-preview-box");
      if (!previewBox) return;

      if (!selectedDate) {
        previewBox.innerHTML = `
          <div style="text-align:center; padding:12px; color:var(--text-muted); font-size:12.5px;">
            Tap any date above to inspect its schedules and select it for your reservation.
          </div>
        `;
        return;
      }

      const scheds = dateSchedules[selectedDate] || [];
      const [pY, pM, pD] = selectedDate.split("-");
      const dateObj = new Date(Number(pY), Number(pM) - 1, Number(pD));
      const dateFormatted = dateObj.toLocaleDateString("en-US", { weekday: "long", year: "numeric", month: "long", day: "numeric" });

      if (scheds.length > 0) {
        previewBox.innerHTML = `
          <div style="background:rgba(245,158,11,0.08); border:1.5px solid rgba(245,158,11,0.35); border-radius:10px; padding:12px 14px;">
            <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:8px; flex-wrap:wrap; gap:6px;">
              <span style="font-size:13px; font-weight:800; color:#D97706; display:flex; align-items:center; gap:6px;">
                ${icon("alertTriangle")} ${scheds.length} Existing Schedule${scheds.length > 1 ? "s" : ""} on ${dateFormatted}
              </span>
              <span style="font-size:10.5px; font-weight:700; color:#D97706; text-transform:uppercase; background:rgba(245,158,11,0.18); padding:2px 8px; border-radius:10px;">
                Reserved Slot
              </span>
            </div>
            <div style="display:flex; flex-direction:column; gap:6px;">
              ${scheds.map((s) => {
                const isConfirmed = /confirm|complete/i.test(s.status || "");
                const statusColor = isConfirmed ? "var(--success, #10B981)" : "#D97706";
                return `
                <div style="display:flex; flex-direction:column; gap:4px; background:var(--card-bg); border:1px solid var(--border); border-radius:6px; padding:8px 12px; font-size:12.5px;">
                  <div style="display:flex; justify-content:space-between; align-items:center;">
                    <div style="display:flex; align-items:center; gap:8px;">
                      <span style="font-weight:800; color:var(--text); display:flex; align-items:center; gap:4px;">
                        ${icon("clock")} ${escapeHtml(s.time)}${s.endTime ? ` – ${escapeHtml(s.endTime)}` : ""}
                      </span>
                      <span style="color:var(--text-muted); font-size:12px;">• ${escapeHtml(s.occasion)}</span>
                    </div>
                    <div style="display:flex; align-items:center; gap:8px;">
                      <span style="font-size:11px; font-weight:700; color:${statusColor}; text-transform:uppercase;">${escapeHtml(s.status)}</span>
                      ${(s.id || s.ref) ? `
                        <button type="button" class="btn btn-ghost" style="color:var(--accent); font-size:11px; padding:2px 6px; height:auto; min-height:0; display:inline-flex; align-items:center; gap:2px;" data-cal-del="${s.id || s.ref}" data-cal-ref="${escapeHtml(s.ref || '')}" data-cal-cust="${escapeHtml(s.customer || 'Event')}">
                          ${icon("trash")} Delete
                        </button>
                      ` : ""}
                    </div>
                  </div>
                  <div style="display:flex; flex-wrap:wrap; gap:12px; color:var(--text-muted); font-size:11.5px;">
                    ${s.customer ? `<span style="display:flex; align-items:center; gap:4px;">${icon("users")} ${escapeHtml(s.customer)}</span>` : ""}
                    ${s.venue ? `<span style="display:flex; align-items:center; gap:4px;">${icon("mapPin")} ${escapeHtml(s.venue)}</span>` : ""}
                    <span style="display:flex; align-items:center; gap:4px;">${s.pax || 0} pax</span>
                  </div>
                </div>
              `;
              }).join("")}
            </div>
            <p style="margin:8px 0 10px; font-size:11px; color:var(--text-muted); line-height:1.4;">
              You may still proceed with booking this date if your preferred event slot does not conflict.
            </p>
            ${!viewOnly ? `
            <button type="button" class="btn btn-primary" id="btn-select-cal-day" style="width:100%; padding:9px; font-weight:800; display:inline-flex; align-items:center; justify-content:center; gap:6px;">
              ${icon("check")} Select ${selectedDate} &amp; Proceed
            </button>` : ""}
          </div>
        `;
      } else {
        previewBox.innerHTML = `
          <div style="background:rgba(16,185,129,0.08); border:1.5px solid rgba(16,185,129,0.25); border-radius:10px; padding:12px 14px;">
            <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:4px;">
              <span style="font-size:13px; font-weight:800; color:var(--success); display:flex; align-items:center; gap:6px;">
                ${icon("checkCircle")} Fully Available Date: ${dateFormatted}
              </span>
            </div>
            <p style="margin:0 0 10px; font-size:12px; color:var(--text-muted);">
              No catering events scheduled on this date. All time slots are open!
            </p>
            ${!viewOnly ? `
            <button type="button" class="btn btn-primary" id="btn-select-cal-day" style="width:100%; padding:9px; font-weight:800; display:inline-flex; align-items:center; justify-content:center; gap:6px;">
              ${icon("check")} Select ${selectedDate} &amp; Proceed
            </button>` : ""}
          </div>
        `;
      }

      previewBox.querySelectorAll("[data-cal-del]").forEach((btn) => {
        btn.addEventListener("click", async (e) => {
          e.stopPropagation();
          const target = btn.dataset.calDel;
          const ref = btn.dataset.calRef || target;
          const cust = btn.dataset.calCust || "this booking";
          const confirmed = await confirmWithSlider({
            title: "Delete Booking",
            message: `Are you sure you want to delete/cancel booking ${ref} for ${cust}?`,
            submessage: "This will remove it from the tablet and sync the cancellation to Central Server.",
            sliderLabel: "Slide to delete ➔",
          });
          if (!confirmed) return;
          const ok = await api.deleteBooking(target);
          if (ok) {
            toast(`Booking ${ref} was deleted.`, "success");
            renderMonth();
          } else {
            toast("Failed to delete booking.", "error");
          }
        });
      });

      previewBox.querySelector("#btn-select-cal-day")?.addEventListener("click", () => {
        if (onSelectDate) onSelectDate(selectedDate);
        closeModal(modalId);
        toast(`Selected date: ${selectedDate}`, "success");
      });
    }

    container.querySelector("#cal-prev-month")?.addEventListener("click", () => {
      if (viewMonth === 0) { viewMonth = 11; viewYear--; } else { viewMonth--; }
      renderMonth();
    });
    container.querySelector("#cal-next-month")?.addEventListener("click", () => {
      if (viewMonth === 11) { viewMonth = 0; viewYear++; } else { viewMonth++; }
      renderMonth();
    });

    container.querySelectorAll(".cal-day-cell[data-date]").forEach((cell) => {
      cell.addEventListener("click", () => {
        updateSelectionView(cell.dataset.date);
      });
      cell.addEventListener("dblclick", () => {
        const picked = cell.dataset.date;
        if (onSelectDate) onSelectDate(picked);
        closeModal(modalId);
        toast(`Selected date: ${picked}`, "success");
      });
      cell.addEventListener("mouseenter", () => {
        if (cell.dataset.date !== selectedDate) {
          cell.style.borderColor = "var(--accent)";
        }
      });
      cell.addEventListener("mouseleave", () => {
        if (cell.dataset.date !== selectedDate) {
          const dStr = cell.dataset.date;
          const cnt = (dateSchedules[dStr] || []).length;
          cell.style.borderColor = cnt > 0 ? "rgba(245,158,11,0.55)" : "var(--border)";
        }
      });
    });

    if (selectedDate) {
      updateSelectionView(selectedDate);
    } else {
      updateSelectionView("");
    }
  }

  renderMonth();
}

window.addEventListener("kiosk:categories-changed", () => {
  menuGroupedCache = {};
  const stepCard = document.querySelector(".wizard-card");
  if (stepCard && stepCard.querySelector("#menu-categories-container")) {
    renderStepMenu(stepCard);
  }
});

