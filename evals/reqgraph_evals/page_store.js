// Where a labelling page keeps answers (inlined into label_page.html and blind_page.html).
// Always in this browser (localStorage), so an HTML file opened from disk works with no network.
// On a claude.ai page that declares db, also in the page's database: one document per person,
// answers/<their id>; the page reads only the viewer's own document, so one rater never sees
// another's answers, and Claude collects the files from there. The file itself is the same CSV
// the Download button gives.
function makeStore(key, { onRemote, status }) {
  const local = (() => {
    try { return JSON.parse(localStorage.getItem(key) || "null"); } catch { return null; }
  })();
  const store = { data: local || { answers: {}, updated: 0 }, where: "browser", csv: () => "" };
  let db = null, doc = null, timer = 0, busy = false, again = false;

  function show(text, warn) { if (status) { status.textContent = text; status.className = warn ? "warn" : ""; } }
  async function push() {
    if (!doc) return;
    if (busy) { again = true; return; }
    busy = true;
    try {
      await doc.set({ key, updated: store.data.updated, rater: store.data.rater || "",
        answers: store.data.answers, csv: store.csv() });
      show("Сохранено в Claude: " + new Date().toLocaleTimeString("ru-RU"));
    } catch (e) {
      show("В Claude не сохранилось, ответы есть в этом браузере. Скачайте файл в конце.", true);
    } finally {
      busy = false;
      if (again) { again = false; push(); }
    }
  }
  store.save = () => {
    store.data.updated = Date.now();
    try { localStorage.setItem(key, JSON.stringify(store.data)); } catch { /* private mode */ }
    if (doc) { clearTimeout(timer); timer = setTimeout(push, 1200); }
  };
  store.download = async (filename) => {
    const text = store.csv();
    const downloads = self.claude ? await self.claude.use("downloads") : null;
    if (downloads) {
      try { await downloads.save({ filename, data: text }); return true; } catch { return false; }
    }
    const blob = new Blob([text], { type: "text/csv;charset=utf-8" });
    const a = Object.assign(document.createElement("a"),
      { href: URL.createObjectURL(blob), download: filename });
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    return true;
  };
  store.connect = async () => {
    if (!self.claude) { show("Ответы сохраняются в этом браузере. В конце скачайте файл."); return; }
    show("Подключаюсь к Claude…");
    const wait = setTimeout(() => show("Claude не отвечает, ответы сохраняются в этом браузере."), 10000);
    try {
      db = await self.claude.use("db");
      const user = db ? await self.claude.use("user") : null;
      const id = user ? await user.id() : null;
      clearTimeout(wait);
      if (!db || !id) { show("Ответы сохраняются в этом браузере. В конце скачайте файл."); return; }
      const ref = db.doc("answers/" + id);
      const snap = await ref.get();
      const remote = snap.exists ? snap.data() : null;
      doc = ref;
      store.where = "claude";
      if (remote && remote.key === key && (remote.updated || 0) > (store.data.updated || 0)) {
        store.data = JSON.parse(JSON.stringify({ answers: remote.answers || {},
          updated: remote.updated, rater: remote.rater || "" }));
        try { localStorage.setItem(key, JSON.stringify(store.data)); } catch { /* private mode */ }
        onRemote();
        show("Ответы загружены из Claude.");
      } else if (Object.keys(store.data.answers).length) {
        push();
      } else {
        show("Ответы сохраняются в Claude сами.");
      }
    } catch (e) {
      clearTimeout(wait);
      show("Ответы сохраняются в этом браузере. В конце скачайте файл.");
    }
  };
  return store;
}
