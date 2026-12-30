export default function ({parentElement, data, setTriggerValue}) {
  const root = parentElement.querySelector(".ledger");
  const fields = [
    ["order_id","Order"], ["category","Exception"], ["carrier","Carrier"],
    ["tier","Tier"], ["invoice_id","Invoice"], ["cents","At risk"]
  ];
  const node = (name, text) => {
    const el = document.createElement(name);
    if (text !== undefined) el.textContent = text;
    return el;
  };
  for (const [key,value] of Object.entries(data.colors)) root.style.setProperty("--"+key,value);
  root.style.colorScheme = data.dark ? "dark" : "light";
  const table = root.querySelector("table");
  const focus = root.getRootNode().activeElement?.dataset?.ref;
  function draw() {
    const key = root.dataset.sort || "cents";
    const asc = root.dataset.direction === "asc";
    const rows = [...data.rows].sort((a,b) => {
      const diff = key === "cents" ? a.cents-b.cents :
        (a[key] || "").localeCompare(b[key] || "");
      return (asc ? diff : -diff) || a.id.localeCompare(b.id);
    });
    const head = node("thead"), header = node("tr"), body = node("tbody");
    for (const [id,label] of fields) {
      const th = node("th"), toggle = node("button",label + (key === id ? (asc ? " ↑" : " ↓") : ""));
      th.scope = "col";
      if (key === id) th.setAttribute("aria-sort",asc ? "ascending" : "descending");
      toggle.onclick = () => {
        root.dataset.sort = id;
        root.dataset.direction = key === id && asc ? "desc" : "asc";
        draw();
        root.scrollTop = 0;
        root.querySelector("th[aria-sort] button").focus({preventScroll:true});
      };
      th.append(toggle);
      header.append(th);
    }
    head.append(header);
    for (const item of rows) {
      const tr = node("tr");
      tr.classList.toggle("selected",item.id === data.selected);
      tr.title = item.reason;
      for (const [id,label] of fields) {
        const td = node("td"), active = item.id === data.selected;
        td.dataset.label = label;
        if (id === "order_id") {
          const button = node("button", item.order_id);
          button.setAttribute("aria-label","Inspect "+item.id);
          button.setAttribute("aria-pressed",String(active));
          button.dataset.ref = item.id;
          td.append(button);
        } else if (id === "category") {
          const badge = node("span",item.category);
          badge.className = "badge";
          td.append(badge);
        } else td.textContent = id === "cents" ? item.amount : item[id] || "—";
        tr.append(td);
      }
      tr.onclick = () => setTriggerValue("picked",item.id);
      body.append(tr);
    }
    table.replaceChildren(head,body);
    if (focus) [...body.querySelectorAll("button")].find(b=>b.dataset.ref===focus)?.focus({preventScroll:true});
  }
  draw();
  const current = root.querySelector(".selected");
  if (current && root.dataset.last !== data.selected) {
    if (current.offsetTop < root.scrollTop+35 || current.offsetTop+current.offsetHeight > root.scrollTop+root.clientHeight)
      root.scrollTop = Math.max(0,current.offsetTop-42);
    root.dataset.last = data.selected;
  }
}
