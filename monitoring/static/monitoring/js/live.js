(function () {
  const root = document.querySelector("[data-live]");
  if (!root) return;

  const url = root.dataset.liveUrl;
  const pill = root.querySelector("[data-live-pill]");

  function setPill(ok) {
    if (!pill) return;
    pill.classList.toggle("is-down", !ok);
    pill.replaceChildren();
    const dot = document.createElement("span");
    dot.className = "dot";
    pill.append(dot, document.createTextNode(ok ? " Live" : " Reconnecting"));
  }

  function card(item, kind) {
    const link = document.createElement("a");
    link.className = "row-card";
    link.href = item.href;
    const badge = document.createElement("span");
    const strong = document.createElement("strong");
    const meta = document.createElement("span");
    meta.className = "meta";
    if (kind === "alert") {
      badge.className = "pill pill-" + item.severity;
      badge.textContent = item.severity_label;
      strong.textContent = item.message;
      meta.textContent = item.code + " · " + item.when;
    } else {
      badge.className = "pill pill-" + item.result;
      badge.textContent = item.result_label;
      strong.textContent = item.equipment;
      meta.textContent = item.site + " · " + item.inspector + " · " + item.when;
    }
    link.append(badge, strong, meta);
    return link;
  }

  function fill(list, items, kind, emptyText) {
    list.replaceChildren();
    if (!items.length) {
      const empty = document.createElement("p");
      empty.className = "empty";
      empty.textContent = emptyText;
      list.append(empty);
      return;
    }
    items.forEach(function (item) {
      list.append(card(item, kind));
    });
  }

  function csrfToken() {
    const match = document.cookie.match(/(?:^|; )csrftoken=([^;]*)/);
    return match ? decodeURIComponent(match[1]) : "";
  }

  function alertArticle(item, canAck) {
    const article = document.createElement("article");
    article.className = "row-card" + (item.resolved ? " is-muted" : "");
    const badge = document.createElement("span");
    badge.className = "pill pill-" + item.severity;
    badge.textContent = item.severity_label;
    const strong = document.createElement("strong");
    strong.textContent = item.message;
    const meta = document.createElement("span");
    meta.className = "meta";
    meta.textContent = item.code + " · " + item.equipment + " · " + item.when;
    const link = document.createElement("a");
    link.className = "inline-link";
    link.href = item.href;
    link.textContent = item.link_label;
    article.append(badge, strong, meta, link);
    if (item.action_url) {
      const work = document.createElement("a");
      work.className = "inline-link";
      work.href = item.action_url;
      work.textContent = "Corrective action";
      article.append(work);
    }
    const note = document.createElement("span");
    note.className = "meta";
    if (item.resolved) {
      note.textContent = item.resolved_label;
      article.append(note);
    } else if (item.seen) {
      note.textContent = item.seen_label;
      article.append(note);
    } else if (canAck) {
      const form = document.createElement("form");
      form.method = "post";
      form.action = item.ack_url;
      const token = document.createElement("input");
      token.type = "hidden";
      token.name = "csrfmiddlewaretoken";
      token.value = csrfToken();
      const button = document.createElement("button");
      button.className = "btn btn-quiet";
      button.type = "submit";
      button.textContent = "Acknowledge";
      form.append(token, button);
      article.append(form);
    }
    return article;
  }

  let pending = false;

  async function tick() {
    if (document.hidden || pending) return;
    pending = true;
    try {
      const target = new URL(url, window.location.href);
      if (root.dataset.liveView === "alerts") {
        const params = new URLSearchParams(window.location.search);
        params.set("view", "alerts");
        target.search = params.toString();
      }
      const response = await fetch(target, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) throw new Error("live status failed");
      const data = await response.json();
      if (!data.counts) data.counts = {};
      Object.keys(data.counts).forEach(function (key) {
        const node = document.querySelector('[data-count="' + key + '"]');
        if (node) node.textContent = data.counts[key];
      });
      document.querySelectorAll("[data-open-alerts]").forEach(function (node) {
        node.textContent = data.open_alerts;
      });
      const dueCount = document.querySelector("[data-due-count]");
      const overdueCount = document.querySelector("[data-overdue-count]");
      if (dueCount && data.due_today_count != null) dueCount.textContent = data.due_today_count;
      if (overdueCount && data.overdue_count != null) overdueCount.textContent = data.overdue_count;
      const badge = document.querySelector("[data-nav-alerts]");
      if (badge) {
        badge.textContent = data.open_alerts ? String(data.open_alerts) : "";
        badge.classList.toggle("is-hidden", !data.open_alerts);
      }
      const alerts = document.querySelector("[data-alert-list]");
      const inspections = document.querySelector("[data-inspection-list]");
      if (alerts && root.dataset.liveView === "alerts") {
        alerts.replaceChildren();
        if (!data.alerts.length) {
          const empty = document.createElement("p");
          empty.className = "empty";
          empty.textContent = "No alerts yet.";
          alerts.append(empty);
        } else {
          data.alerts.forEach(function (item) {
            alerts.append(alertArticle(item, data.can_ack));
          });
        }
      } else if (alerts) {
        fill(alerts, data.alerts, "alert", "No open alerts.");
      }
      if (inspections) {
        fill(
          inspections,
          data.inspections,
          "inspection",
          "No inspections yet."
        );
      }
      const updated = document.querySelector("[data-updated]");
      if (updated) updated.textContent = "Updated " + data.updated_at;
      setPill(true);
    } catch (error) {
      setPill(false);
    } finally {
      pending = false;
    }
  }

  document.addEventListener("visibilitychange", function () {
    if (!document.hidden) tick();
  });

  // The HTML already has the current lists. Wait one interval so the first
  // paint is not followed by a second copy of the same request.
  window.setTimeout(function () {
    tick();
    window.setInterval(tick, 5000);
  }, 5000);
})();
