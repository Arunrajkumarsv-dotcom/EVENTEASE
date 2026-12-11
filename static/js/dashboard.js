/**
 * EVENTEASE – Student & Admin Dashboard Scripts (Editorial Chart.js + Modals + Confirmations)
 */

(function () {
  "use strict";

  function initAdminCharts() {
    const dataEl = document.getElementById("adminAnalyticsData");
    if (!dataEl || typeof window.Chart === "undefined") return;

    let analytics;
    try {
      analytics = JSON.parse(dataEl.textContent || "{}");
    } catch (_e) {
      return;
    }

    Chart.defaults.color = "#A1A1A1";
    Chart.defaults.borderColor = "#222222";
    Chart.defaults.font.family = "'Manrope', sans-serif";

    const monthlyCanvas = document.getElementById("monthlyRegistrationsChart");
    if (monthlyCanvas && analytics.monthly) {
      new Chart(monthlyCanvas, {
        type: "line",
        data: {
          labels: analytics.monthly.labels.length ? analytics.monthly.labels : ["No Data"],
          datasets: [
            {
              label: "Confirmed Passes",
              data: analytics.monthly.values.length ? analytics.monthly.values : [0],
              borderColor: "#C7FF36",
              backgroundColor: "rgba(199, 255, 54, 0.14)",
              pointBackgroundColor: "#C7FF36",
              pointBorderColor: "#080808",
              pointRadius: 5,
              borderWidth: 2.5,
              fill: true,
              tension: 0.32,
            },
          ],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          plugins: { legend: { display: false } },
          scales: {
            y: { beginAtZero: true, ticks: { precision: 0 } },
          },
        },
      });
    }

    const categoriesCanvas = document.getElementById("popularCategoriesChart");
    if (categoriesCanvas && analytics.categories) {
      new Chart(categoriesCanvas, {
        type: "doughnut",
        data: {
          labels: analytics.categories.labels.length ? analytics.categories.labels : ["No Data"],
          datasets: [
            {
              data: analytics.categories.values.length ? analytics.categories.values : [1],
              backgroundColor: [
                "#C7FF36",
                "#F4F2EA",
                "#9FE000",
                "#737373",
                "#D9FF7A",
                "#525252",
                "#E5E5E5",
                "#3B3B3B",
              ],
              borderColor: "#111111",
              borderWidth: 2,
            },
          ],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          cutout: "62%",
          plugins: {
            legend: {
              position: "bottom",
              labels: { boxWidth: 10, padding: 10, font: { size: 11 } },
            },
          },
        },
      });
    }

    const participationCanvas = document.getElementById("eventParticipationChart");
    if (participationCanvas && analytics.participation) {
      new Chart(participationCanvas, {
        type: "bar",
        data: {
          labels: analytics.participation.labels,
          datasets: [
            {
              label: "Confirmed",
              data: analytics.participation.registered,
              backgroundColor: "#C7FF36",
              borderRadius: 2,
            },
            {
              label: "Remaining",
              data: analytics.participation.remaining,
              backgroundColor: "#292929",
              borderRadius: 2,
            },
          ],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          scales: {
            x: { stacked: true },
            y: { stacked: true, beginAtZero: true, ticks: { precision: 0 } },
          },
        },
      });
    }
  }

  function initEditEventModal() {
    const editButtons = document.querySelectorAll(".js-edit-event-btn");
    const editForm = document.getElementById("editEventForm");
    if (!editButtons.length || !editForm) return;

    editButtons.forEach((btn) => {
      btn.addEventListener("click", () => {
        let ev;
        try {
          ev = JSON.parse(btn.dataset.event || "{}");
        } catch (_e) {
          return;
        }

        editForm.action = `/admin/events/${encodeURIComponent(ev.id)}/edit`;
        document.getElementById("editTitle").value = ev.title || "";
        document.getElementById("editTagline").value = ev.tagline || "";
        document.getElementById("editCategory").value = ev.category || "";
        document.getElementById("editEventType").value = ev.event_type || "Event";
        document.getElementById("editDate").value = ev.date || "";
        document.getElementById("editTime").value = ev.time || "";
        document.getElementById("editVenue").value = ev.venue || "";
        document.getElementById("editOrganizer").value = ev.organizer || "";
        document.getElementById("editOrganizerEmail").value = ev.organizer_email || "";
        document.getElementById("editDeadline").value = ev.registration_deadline || "";
        document.getElementById("editCapacity").value = ev.capacity || 50;
        document.getElementById("editImage").value = ev.image || "";
        document.getElementById("editPrizes").value = ev.prizes || "";
        document.getElementById("editEligibility").value = ev.eligibility || "";
        document.getElementById("editDescription").value = ev.description || "";
        document.getElementById("editRules").value = Array.isArray(ev.rules) ? ev.rules.join("\n") : "";
        document.getElementById("editRegOpen").checked = Boolean(ev.registration_open);
        document.getElementById("editFeatured").checked = Boolean(ev.featured);
      });
    });
  }

  function initParticipantsModal() {
    const buttons = document.querySelectorAll(".js-view-participants-btn");
    const modalBody = document.getElementById("participantsModalBody");
    const modalTitle = document.getElementById("participantsModalTitle");
    const modalExportBtn = document.getElementById("participantsModalExportBtn");
    if (!buttons.length || !modalBody) return;

    function esc(s) {
      const d = document.createElement("div");
      d.textContent = s ?? "";
      return d.innerHTML;
    }

    buttons.forEach((btn) => {
      btn.addEventListener("click", async () => {
        const eventId = btn.dataset.eventId;
        const eventTitle = btn.dataset.eventTitle;
        if (modalTitle) modalTitle.textContent = `Participants — ${eventTitle}`;
        if (modalExportBtn) modalExportBtn.href = `/admin/events/${encodeURIComponent(eventId)}/export`;
        modalBody.innerHTML = `<div class="text-center py-4 text-muted">Loading participants from JSON storage...</div>`;

        try {
          const res = await fetch(`/admin/events/${encodeURIComponent(eventId)}/participants`);
          const data = await res.json();
          const list = data.participants || [];

          if (!list.length) {
            modalBody.innerHTML = `<div class="text-center py-4 text-muted">No students have registered for this event yet.</div>`;
            return;
          }

          const rows = list
            .map(
              (p) => `
              <tr>
                <td><code>${esc(p.registration_id)}</code></td>
                <td>
                  <div class="fw-semibold text-bone">${esc(p.student_name)}</div>
                  <div class="small text-muted">${esc(p.student_id)} &bull; ${esc(p.student_email)}</div>
                </td>
                <td>${esc(p.department)} (${esc(p.year)})</td>
                <td>${esc(p.registered_at)}</td>
                <td>
                  <span class="pill-badge ${p.status === "Confirmed" ? "pill-status-success" : "pill-status-danger"}">
                    ${esc(p.status)}
                  </span>
                </td>
              </tr>`
            )
            .join("");

          modalBody.innerHTML = `
            <div class="ee-table-wrapper">
              <table class="ee-table">
                <thead>
                  <tr>
                    <th>Reg ID</th>
                    <th>Student</th>
                    <th>Department & Year</th>
                    <th>Registered At</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>${rows}</tbody>
              </table>
            </div>
          `;
        } catch (_err) {
          modalBody.innerHTML = `<div class="text-danger py-3">Unable to fetch participant records.</div>`;
        }
      });
    });
  }

  function initConfirmDialog() {
    const confirmModalEl = document.getElementById("eeConfirmModal");
    if (!confirmModalEl || typeof window.bootstrap === "undefined") return;

    const confirmModal = new bootstrap.Modal(confirmModalEl);
    const titleEl = document.getElementById("eeConfirmTitle");
    const messageEl = document.getElementById("eeConfirmMessage");
    const proceedBtn = document.getElementById("eeConfirmProceedBtn");
    let pendingForm = null;

    document.addEventListener("submit", (event) => {
      const form = event.target.closest("form[data-confirm-message]");
      if (!form || form.dataset.confirmed === "true") return;

      event.preventDefault();
      pendingForm = form;
      if (titleEl) titleEl.textContent = form.dataset.confirmTitle || "Confirm Action";
      if (messageEl) messageEl.textContent = form.dataset.confirmMessage;
      confirmModal.show();
    });

    if (proceedBtn) {
      proceedBtn.addEventListener("click", () => {
        if (pendingForm) {
          pendingForm.dataset.confirmed = "true";
          confirmModal.hide();
          pendingForm.submit();
        }
      });
    }
  }

  function initSidebarNav() {
    const links = document.querySelectorAll(".sidebar-nav-link[href^='#']");
    if (!links.length) return;
    links.forEach((link) => {
      link.addEventListener("click", () => {
        links.forEach((l) => l.classList.remove("active"));
        link.classList.add("active");
      });
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    initAdminCharts();
    initEditEventModal();
    initParticipantsModal();
    initConfirmDialog();
    initSidebarNav();
  });
})();
