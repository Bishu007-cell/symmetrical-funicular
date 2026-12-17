/* NexusFlow Client-Side Interactivity: Quick Capture, Notifications, Kanban, Autosave, Clock */

(function () {
  "use strict";

  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || "";

  // Automatically dismiss transient feedback alerts.
  document.querySelectorAll(".alert[data-auto-dismiss]").forEach((alert) => {
    const delay = Number(alert.dataset.autoDismiss) || 6000;
    const timer = window.setTimeout(() => {
      if (alert.isConnected && window.bootstrap) {
        bootstrap.Alert.getOrCreateInstance(alert).close();
      }
    }, delay);
    alert.addEventListener("close.bs.alert", () => window.clearTimeout(timer), { once: true });
  });

  // Remember desktop sidebar preference between page loads.
  const shell = document.querySelector(".nf-shell");
  const sidebarToggles = document.querySelectorAll(".nf-sidebar-toggle");
  const sidebarStorageKey = "nf_sidebar_collapsed";
  if (shell && sidebarToggles.length) {
    try {
      if (localStorage.getItem(sidebarStorageKey) === "true") {
        shell.classList.add("nf-sidebar-collapsed");
      }
    } catch (_) {}

    const syncSidebarToggle = () => {
      const collapsed = shell.classList.contains("nf-sidebar-collapsed");
      sidebarToggles.forEach((toggle) => {
        const label = collapsed ? "Expand sidebar" : "Collapse sidebar";
        toggle.setAttribute("aria-label", label);
        toggle.setAttribute("title", label);
        toggle.setAttribute("aria-expanded", String(!collapsed));
        const icon = toggle.querySelector("i");
        if (icon) icon.className = `bi ${collapsed ? "bi-chevron-right" : "bi-chevron-left"}`;
      });
      document.querySelectorAll("aside.nf-sidebar .nf-nav-link").forEach((link) => {
        if (collapsed) link.title = link.textContent.trim();
        else link.removeAttribute("title");
      });
    };

    sidebarToggles.forEach((toggle) => {
      toggle.addEventListener("click", () => {
        shell.classList.toggle("nf-sidebar-collapsed");
        try {
          localStorage.setItem(sidebarStorageKey, String(shell.classList.contains("nf-sidebar-collapsed")));
        } catch (_) {}
        syncSidebarToggle();
      });
    });
    syncSidebarToggle();
  }

  // 0. Register Service Worker for Mobile & Desktop System Notifications
  let swRegistration = null;
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker
      .register("/sw.js")
      .then((reg) => {
        swRegistration = reg;
      })
      .catch(() => {});
  }

  window.nfShowSystemNotification = async function (title, body, url) {
    if (!("Notification" in window)) return false;
    if (Notification.permission === "default") {
      await Notification.requestPermission();
    }
    if (Notification.permission !== "granted") return false;

    const options = {
      body: body || "",
      tag: "nf-reminder-" + Date.now(),
      renotify: true,
      vibrate: [200, 100, 200],
      data: { url: url || "/reminders" },
    };

    try {
      if (swRegistration) {
        await swRegistration.showNotification(title, options);
        return true;
      }
      if ("serviceWorker" in navigator) {
        const reg = await navigator.serviceWorker.ready;
        await reg.showNotification(title, options);
        return true;
      }
    } catch (_) {}

    try {
      new Notification(title, options);
      return true;
    } catch (_) {
      return false;
    }
  };

  // 1. Live Clock
  function updateClock() {
    const el = document.getElementById("nf-live-clock");
    if (!el) return;
    const now = new Date();
    el.textContent = now.toLocaleString(undefined, {
      weekday: "short",
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  }
  updateClock();
  setInterval(updateClock, 30000);

  // 2. Keyboard Shortcuts (Ctrl+K -> Search, Alt+N -> Quick Capture)
  document.addEventListener("keydown", function (e) {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      const searchInput = document.getElementById("nf-global-search-input");
      if (searchInput) searchInput.focus();
    }
    if (e.altKey && e.key.toLowerCase() === "n") {
      e.preventDefault();
      const modalEl = document.getElementById("quickCaptureModal");
      if (modalEl && window.bootstrap) {
        bootstrap.Modal.getOrCreateInstance(modalEl).show();
      }
    }
  });

  // 3. Offline Notification Sound (Web Audio API)
  function playChime() {
    if (document.body.dataset.soundEnabled !== "true") return;
    try {
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(660, ctx.currentTime);
      osc.frequency.exponentialRampToValueAtTime(880, ctx.currentTime + 0.15);
      gain.gain.setValueAtTime(0.08, ctx.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.35);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start();
      osc.stop(ctx.currentTime + 0.35);
    } catch (_) {}
  }

  // 4. Reminder & Notification Polling
  let lastNotifId = parseInt(localStorage.getItem("nf_last_notif_id") || "0", 10);

  async function pollNotifications() {
    if (document.body.dataset.notificationsEnabled !== "true") return;
    try {
      const res = await fetch("/reminders/api/notifications", {
        headers: { "X-Requested-With": "XMLHttpRequest" },
      });
      if (!res.ok) return;
      const data = await res.json();

      const badge = document.getElementById("nf-notif-badge");
      if (badge) {
        badge.textContent = data.unread_count;
        badge.classList.toggle("d-none", data.unread_count === 0);
      }

      const listEl = document.getElementById("nf-notif-list");
      if (listEl) {
        if (!data.notifications.length) {
          listEl.innerHTML = '<div class="p-3 text-center text-muted small">No notifications yet.</div>';
        } else {
          listEl.innerHTML = data.notifications
            .map(
              (n) => `
              <div class="p-2 border-bottom ${n.is_read ? "opacity-75" : "bg-body-tertiary"}">
                <div class="d-flex justify-content-between align-items-start gap-2">
                  <strong class="small">${escapeHtml(n.title)}</strong>
                  ${!n.is_read ? `<button class="btn btn-sm btn-link p-0 text-decoration-none nf-mark-read" data-id="${n.id}">Mark read</button>` : ""}
                </div>
                <div class="small text-muted">${escapeHtml(n.message)}</div>
                <div class="text-muted" style="font-size:0.7rem;">${escapeHtml(n.created_at)}</div>
              </div>`
            )
            .join("");
        }
      }

      // Trigger mobile/desktop system notification + audio chime for brand-new unread items
      const newestUnread = data.notifications.find((n) => !n.is_read && n.id > lastNotifId);
      if (newestUnread) {
        lastNotifId = newestUnread.id;
        localStorage.setItem("nf_last_notif_id", String(lastNotifId));
        playChime();
        window.nfShowSystemNotification(newestUnread.title, newestUnread.message, "/reminders");
      }
    } catch (_) {}
  }

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  document.addEventListener("click", async function (e) {
    const choiceOption = e.target.closest("[data-choice-value]");
    if (choiceOption) {
      const choice = choiceOption.closest("[data-nf-custom-choice]");
      if (choice) {
        const valueInput = choice.querySelector("[data-choice-input]");
        const label = choice.querySelector("[data-choice-label]");
        if (valueInput) valueInput.value = choiceOption.dataset.choiceValue;
        if (label) label.textContent = choiceOption.textContent.trim();
        choice.querySelectorAll("[data-choice-value]").forEach((option) => {
          const selected = option === choiceOption;
          option.classList.toggle("active", selected);
          option.setAttribute("aria-selected", String(selected));
        });
        const toggle = choice.querySelector("[data-bs-toggle='dropdown']");
        if (toggle && window.bootstrap) {
          bootstrap.Dropdown.getOrCreateInstance(toggle).hide();
        }
      }
    }

    const readBtn = e.target.closest(".nf-mark-read");
    if (readBtn) {
      e.preventDefault();
      const id = readBtn.dataset.id;
      await fetch(`/reminders/api/notifications/${id}/read`, {
        method: "POST",
        headers: { "X-CSRF-Token": csrfToken },
      });
      pollNotifications();
    }
    const readAllBtn = e.target.closest("#nf-mark-all-read");
    if (readAllBtn) {
      e.preventDefault();
      await fetch("/reminders/api/notifications/read-all", {
        method: "POST",
        headers: { "X-CSRF-Token": csrfToken },
      });
      pollNotifications();
    }
  });

  if (document.getElementById("nf-notif-badge")) {
    pollNotifications();
    setInterval(pollNotifications, 15000);
  }

  // 5. Kanban Drag & Drop
  let draggedTaskId = null;
  document.querySelectorAll(".nf-kanban-card").forEach((card) => {
    card.addEventListener("dragstart", () => {
      draggedTaskId = card.dataset.taskId;
      card.classList.add("opacity-50");
    });
    card.addEventListener("dragend", () => {
      card.classList.remove("opacity-50");
      draggedTaskId = null;
    });
  });

  document.querySelectorAll(".nf-kanban-col").forEach((col) => {
    col.addEventListener("dragover", (e) => {
      e.preventDefault();
      col.classList.add("drag-over");
    });
    col.addEventListener("dragleave", () => {
      col.classList.remove("drag-over");
    });
    col.addEventListener("drop", async (e) => {
      e.preventDefault();
      col.classList.remove("drag-over");
      if (!draggedTaskId) return;
      const newStatus = col.dataset.status;
      const res = await fetch(`/tasks/${draggedTaskId}/move-status`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrfToken,
        },
        body: JSON.stringify({ status: newStatus }),
      });
      if (res.ok) {
        window.location.reload();
      }
    });
  });

  // 6. Debounced Note Autosave
  const noteEditor = document.getElementById("nf-note-autosave-form");
  if (noteEditor) {
    const noteId = noteEditor.dataset.noteId;
    const titleEl = noteEditor.querySelector('[name="title"]');
    const contentEl = noteEditor.querySelector('[name="content"]');
    const statusEl = document.getElementById("nf-autosave-status");
    let timer = null;

    const triggerAutosave = () => {
      clearTimeout(timer);
      if (statusEl) statusEl.textContent = "Saving...";
      timer = setTimeout(async () => {
        try {
          const res = await fetch(`/notes/${noteId}/autosave`, {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              "X-CSRF-Token": csrfToken,
            },
            body: JSON.stringify({
              title: titleEl ? titleEl.value : "",
              content: contentEl ? contentEl.value : "",
            }),
          });
          if (res.ok && statusEl) {
            statusEl.textContent = "Saved automatically";
          }
        } catch (_) {
          if (statusEl) statusEl.textContent = "Autosave offline";
        }
      }, 900);
    };

    if (titleEl) titleEl.addEventListener("input", triggerAutosave);
    if (contentEl) contentEl.addEventListener("input", triggerAutosave);
  }
})();
