/**
 * EVENTEASE – Main Interactive Scripts (Explore live filtering, editorial cards, toasts)
 */

(function () {
  "use strict";

  function renderLucideIcons() {
    if (window.lucide && typeof window.lucide.createIcons === "function") {
      window.lucide.createIcons();
    }
  }

  function initFlashToasts() {
    const toasts = document.querySelectorAll(".ee-alert[data-auto-dismiss='true']");
    toasts.forEach((toast) => {
      setTimeout(() => {
        toast.style.transition = "opacity 0.35s ease, transform 0.35s ease";
        toast.style.opacity = "0";
        toast.style.transform = "translateY(8px)";
        setTimeout(() => toast.remove(), 360);
      }, 5500);
    });
  }

  function initExplorePage() {
    const exploreGrid = document.getElementById("exploreEventsGrid");
    if (!exploreGrid) return;

    const searchInput = document.getElementById("filterSearch");
    const categorySelect = document.getElementById("filterCategory");
    const dateSelect = document.getElementById("filterDate");
    const typeSelect = document.getElementById("filterType");
    const sortSelect = document.getElementById("filterSort");
    const resetBtn = document.getElementById("resetFiltersBtn");
    const resultCount = document.getElementById("exploreResultCount");
    const gridViewBtn = document.getElementById("gridViewBtn");
    const listViewBtn = document.getElementById("listViewBtn");

    if (gridViewBtn && listViewBtn) {
      gridViewBtn.addEventListener("click", () => {
        exploreGrid.classList.remove("list-view");
        gridViewBtn.classList.add("btn-ee-primary");
        gridViewBtn.classList.remove("btn-ee-secondary");
        listViewBtn.classList.add("btn-ee-secondary");
        listViewBtn.classList.remove("btn-ee-primary");
      });

      listViewBtn.addEventListener("click", () => {
        exploreGrid.classList.add("list-view");
        listViewBtn.classList.add("btn-ee-primary");
        listViewBtn.classList.remove("btn-ee-secondary");
        gridViewBtn.classList.add("btn-ee-secondary");
        gridViewBtn.classList.remove("btn-ee-primary");
      });
    }

    function escapeHtml(text) {
      const div = document.createElement("div");
      div.textContent = text ?? "";
      return div.innerHTML;
    }

    function buildEventCardHtml(ev, idx, total) {
      const numLabel = String(idx + 1).padStart(2, "0");
      const useAsymmetric = total > 2;
      const colClass = useAsymmetric && idx === 0
        ? "col-lg-8"
        : useAsymmetric && idx === 1
          ? "col-lg-4"
          : "col-md-6 col-lg-4";
      const leadClass = useAsymmetric && idx === 0 ? "explore-lead-card" : "";

      const actionLabel = ev.is_registered
        ? "Registered • View Pass"
        : ev.can_register
          ? "View & Register"
          : ev.status_label;

      return `
        <div class="${colClass}">
          <article class="event-card ${leadClass}">
            <div class="event-card-media">
              <img src="${escapeHtml(ev.image)}" alt="${escapeHtml(ev.title)}" loading="lazy" />
              <div class="event-card-badges">
                <span class="pill-badge pill-category">${escapeHtml(ev.category)}</span>
                <span class="pill-badge pill-status-${escapeHtml(ev.status_tone)}">${escapeHtml(ev.status_label)}</span>
              </div>
              <div class="event-number-tag">${numLabel}</div>
            </div>
            <div class="event-card-body">
              <div class="d-flex justify-content-between align-items-start gap-2 mb-2">
                <h2 class="h4 fw-bold text-uppercase mb-0">${escapeHtml(ev.title)}</h2>
                <span class="font-sub text-uppercase text-lime" style="font-size: 0.68rem; letter-spacing: 0.08em;">${escapeHtml(ev.pretty_date)}</span>
              </div>
              <p class="text-muted small mb-3">${escapeHtml((ev.tagline || ev.description || "").slice(0, 96))}</p>

              <div class="event-meta-row">
                <i data-lucide="clock" width="14" height="14" class="text-lime"></i>
                <span>${escapeHtml(ev.time)}</span>
              </div>
              <div class="event-meta-row mb-3">
                <i data-lucide="map-pin" width="14" height="14" class="text-lime"></i>
                <span>${escapeHtml(ev.venue)}</span>
              </div>

              <div class="mt-auto">
                <div class="d-flex justify-content-between small mb-1">
                  <span class="text-muted">Capacity Status</span>
                  <span class="fw-bold text-bone">${ev.available_seats} / ${ev.capacity} left</span>
                </div>
                <div class="seat-progress-track mb-3">
                  <div class="seat-progress-fill" style="width: ${ev.fill_percent}%"></div>
                </div>
                <a href="/events/${encodeURIComponent(ev.id)}" class="btn-ee-primary btn-ee-sm w-100">
                  <span>${escapeHtml(actionLabel)}</span>
                  <i data-lucide="arrow-up-right" width="14" height="14"></i>
                </a>
              </div>
            </div>
          </article>
        </div>
      `;
    }

    function buildEmptyStateHtml() {
      return `
        <div class="col-12">
          <div class="ed-panel text-center p-5 my-2">
            <h3 class="h3 fw-bold text-uppercase mb-2">No Matching Events Found</h3>
            <p class="text-muted mb-4">Clear your search query or switch category and date filters.</p>
            <button type="button" id="inlineResetFilters" class="btn-ee-primary btn-ee-sm">
              <i data-lucide="rotate-ccw" width="14" height="14"></i>
              <span>Reset All Filters</span>
            </button>
          </div>
        </div>
      `;
    }

    let debounceTimer = null;

    async function fetchFilteredEvents() {
      const params = new URLSearchParams({
        q: searchInput ? searchInput.value.trim() : "",
        category: categorySelect ? categorySelect.value : "all",
        date: dateSelect ? dateSelect.value : "all",
        type: typeSelect ? typeSelect.value : "all",
        sort: sortSelect ? sortSelect.value : "upcoming",
      });

      const newUrl = `${window.location.pathname}?${params.toString()}`;
      window.history.replaceState({}, "", newUrl);

      exploreGrid.style.opacity = "0.4";
      exploreGrid.style.transition = "opacity 0.2s ease";

      try {
        const res = await fetch(`/api/events?${params.toString()}`);
        const data = await res.json();

        if (resultCount) {
          resultCount.textContent = `${data.count} event${data.count === 1 ? "" : "s"}`;
        }

        if (!data.events || data.events.length === 0) {
          exploreGrid.innerHTML = buildEmptyStateHtml();
          const inlineReset = document.getElementById("inlineResetFilters");
          if (inlineReset) inlineReset.addEventListener("click", resetFilters);
        } else {
          exploreGrid.innerHTML = data.events
            .map((ev, idx) => buildEventCardHtml(ev, idx, data.events.length))
            .join("");
        }

        renderLucideIcons();
        exploreGrid.style.opacity = "1";

        if (window.gsap && data.events && data.events.length) {
          gsap.from(exploreGrid.children, {
            y: 18,
            opacity: 0,
            duration: 0.35,
            stagger: 0.04,
            ease: "power2.out",
            clearProps: "transform",
          });
        }
      } catch (_err) {
        exploreGrid.style.opacity = "1";
      }
    }

    function resetFilters() {
      if (searchInput) searchInput.value = "";
      if (categorySelect) categorySelect.value = "all";
      if (dateSelect) dateSelect.value = "all";
      if (typeSelect) typeSelect.value = "all";
      if (sortSelect) sortSelect.value = "upcoming";
      fetchFilteredEvents();
    }

    if (searchInput) {
      searchInput.addEventListener("input", () => {
        clearTimeout(debounceTimer);
        debounceTimer = setTimeout(fetchFilteredEvents, 260);
      });
    }

    [categorySelect, dateSelect, typeSelect, sortSelect].forEach((el) => {
      if (el) el.addEventListener("change", fetchFilteredEvents);
    });

    if (resetBtn) {
      resetBtn.addEventListener("click", resetFilters);
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    renderLucideIcons();
    initFlashToasts();
    initExplorePage();
  });
})();
