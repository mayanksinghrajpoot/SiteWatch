(function () {
  const form = document.querySelector("[data-offline-queue]");
  if (!form || !window.indexedDB) return;

  const DB = "sitewatch";
  const STORE = "rounds";

  function openDb() {
    return new Promise(function (resolve, reject) {
      const request = indexedDB.open(DB, 1);
      request.onupgradeneeded = function () {
        if (!request.result.objectStoreNames.contains(STORE)) {
          request.result.createObjectStore(STORE, { keyPath: "id", autoIncrement: true });
        }
      };
      request.onsuccess = function () { resolve(request.result); };
      request.onerror = function () { reject(request.error); };
    });
  }

  function csrf() {
    const match = document.cookie.match(/(?:^|; )csrftoken=([^;]*)/);
    return match ? decodeURIComponent(match[1]) : "";
  }

  function show(text) {
    let banner = document.querySelector("[data-offline-banner]");
    if (!banner) {
      banner = document.createElement("p");
      banner.className = "message";
      banner.setAttribute("data-offline-banner", "");
      form.before(banner);
    }
    banner.hidden = false;
    banner.textContent = text;
  }

  async function snapshot() {
    const fields = [];
    const files = [];
    const data = new FormData(form);
    for (const pair of data.entries()) {
      const key = pair[0];
      const value = pair[1];
      if (value instanceof File) {
        if (!value.size) continue;
        files.push({
          field: key,
          name: value.name || "photo.jpg",
          type: value.type || "image/jpeg",
          buffer: await value.arrayBuffer(),
        });
      } else {
        fields.push([key, value]);
      }
    }
    return { url: form.action, fields: fields, files: files };
  }

  function toFormData(record) {
    const body = new FormData();
    let token = "";
    record.fields.forEach(function (pair) {
      if (pair[0] === "csrfmiddlewaretoken") token = pair[1];
      else body.append(pair[0], pair[1]);
    });
    body.append("csrfmiddlewaretoken", csrf() || token);
    record.files.forEach(function (file) {
      body.append(file.field, new Blob([file.buffer], { type: file.type }), file.name);
    });
    return body;
  }

  async function remember(record) {
    const db = await openDb();
    await new Promise(function (resolve, reject) {
      const tx = db.transaction(STORE, "readwrite");
      tx.objectStore(STORE).add({ url: record.url, fields: record.fields, files: record.files });
      tx.oncomplete = resolve;
      tx.onerror = function () { reject(tx.error); };
    });
    show("Saved on this phone. It will send when the network returns.");
  }

  async function flush() {
    let db;
    try {
      db = await openDb();
    } catch (error) {
      return;
    }
    const rows = await new Promise(function (resolve, reject) {
      const request = db.transaction(STORE, "readonly").objectStore(STORE).getAll();
      request.onsuccess = function () { resolve(request.result || []); };
      request.onerror = function () { reject(request.error); };
    });
    for (const row of rows) {
      try {
        const response = await fetch(row.url, {
          method: "POST",
          body: toFormData(row),
          credentials: "same-origin",
        });
        if (!response.ok && !response.redirected) continue;
        await new Promise(function (resolve, reject) {
          const tx = db.transaction(STORE, "readwrite");
          tx.objectStore(STORE).delete(row.id);
          tx.oncomplete = resolve;
          tx.onerror = function () { reject(tx.error); };
        });
        if (response.redirected) {
          window.location.assign(response.url);
          return;
        }
      } catch (error) {
        return;
      }
    }
  }

  form.addEventListener("submit", async function (event) {
    event.preventDefault();
    const button = form.querySelector("[type=submit]");
    if (button) button.disabled = true;
    let record;
    try {
      record = await snapshot();
    } catch (error) {
      if (button) button.disabled = false;
      show("Could not read this round.");
      return;
    }
    try {
      const response = await fetch(form.action, {
        method: "POST",
        body: toFormData(record),
        credentials: "same-origin",
      });
      if (response.redirected) {
        window.location.assign(response.url);
        return;
      }
      if (response.ok) {
        const html = await response.text();
        document.open();
        document.write(html);
        document.close();
        return;
      }
      throw new Error("submit failed");
    } catch (error) {
      try {
        await remember(record);
      } catch (storeError) {
        show("The network dropped and this phone could not store the round.");
      }
      if (button) button.disabled = false;
    }
  });

  window.addEventListener("online", flush);
  flush();
})();
