(function () {
  const DB_NAME = "crm_file_drafts_v1";
  const STORE = "files";

  function openDb() {
    return new Promise(function (resolve, reject) {
      const req = indexedDB.open(DB_NAME, 1);
      req.onupgradeneeded = function () {
        const db = req.result;
        if (!db.objectStoreNames.contains(STORE)) db.createObjectStore(STORE);
      };
      req.onsuccess = function () {
        resolve(req.result);
      };
      req.onerror = function () {
        reject(req.error);
      };
    });
  }

  function txDone(tx) {
    return new Promise(function (resolve, reject) {
      tx.oncomplete = function () {
        resolve();
      };
      tx.onerror = function () {
        reject(tx.error);
      };
    });
  }

  async function putFile(key, file) {
    const db = await openDb();
    const tx = db.transaction(STORE, "readwrite");
    tx.objectStore(STORE).put(
      { name: file.name, type: file.type, lastModified: file.lastModified, blob: file },
      key
    );
    await txDone(tx);
    db.close();
  }

  async function getFile(key) {
    const db = await openDb();
    const tx = db.transaction(STORE, "readonly");
    const req = tx.objectStore(STORE).get(key);
    const row = await new Promise(function (resolve, reject) {
      req.onsuccess = function () {
        resolve(req.result || null);
      };
      req.onerror = function () {
        reject(req.error);
      };
    });
    db.close();
    if (!row || !row.blob) return null;
    return new File([row.blob], row.name, { type: row.type, lastModified: row.lastModified });
  }

  async function deletePrefix(prefix) {
    const db = await openDb();
    const tx = db.transaction(STORE, "readwrite");
    const store = tx.objectStore(STORE);
    const req = store.getAllKeys();
    const keys = await new Promise(function (resolve, reject) {
      req.onsuccess = function () {
        resolve(req.result || []);
      };
      req.onerror = function () {
        reject(req.error);
      };
    });
    keys.forEach(function (key) {
      if (String(key).indexOf(prefix) === 0) store.delete(key);
    });
    await txDone(tx);
    db.close();
  }

  function assignFile(input, file) {
    if (!input || !file) return;
    const transfer = new DataTransfer();
    transfer.items.add(file);
    input.files = transfer.files;
    input.dispatchEvent(new Event("change", { bubbles: true }));
  }

  window.crmBindFileDraft = function (form, options) {
    if (!form || !window.indexedDB) return;
    const opts = options || {};
    const scope = opts.scope || form.id || form.getAttribute("action") || "form";
    const prefix = "draft:" + scope + ":";
    const inputs = Array.from(form.querySelectorAll('input[type="file"]'));

    inputs.forEach(function (input) {
      if (!input.name) return;
      input.addEventListener("change", function () {
        const file = input.files && input.files[0];
        if (file) putFile(prefix + input.name, file).catch(function () {});
      });
    });

    Promise.all(
      inputs.map(async function (input) {
        if (!input.name) return;
        if (input.files && input.files.length) return;
        const file = await getFile(prefix + input.name);
        if (file) assignFile(input, file);
      })
    ).catch(function () {});

    form.addEventListener("submit", function () {
      inputs.forEach(function (input) {
        const file = input.files && input.files[0];
        if (file && input.name) putFile(prefix + input.name, file).catch(function () {});
      });
    });

    window.crmClearFileDraft = function () {
      deletePrefix(prefix).catch(function () {});
    };
  };
})();
