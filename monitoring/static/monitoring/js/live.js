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

  async function tick() {
    try {
      const response = await fetch(url, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) throw new Error("live status failed");
      const data = await response.json();
      Object.keys(data.counts).forEach(function (key) {
        const node = document.querySelector('[data-count="' + key + '"]');
        if (node) node.textContent = data.counts[key];
      });
      document.querySelectorAll("[data-open-alerts]").forEach(function (node) {
        node.textContent = data.open_alerts;
      });
      const badge = document.querySelector("[data-nav-alerts]");
      if (badge) {
        badge.textContent = data.open_alerts ? String(data.open_alerts) : "";
        badge.classList.toggle("is-hidden", !data.open_alerts);
      }
      const alerts = document.querySelector("[data-alert-list]");
      const inspections = document.querySelector("[data-inspection-list]");
      if (alerts) {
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
    }
  }

  tick();
  window.setInterval(tick, 5000);
})();
