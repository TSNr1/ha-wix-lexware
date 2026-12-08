globalThis.HTMLElement = class {}; const m = new Map();
globalThis.customElements = { get: (t) => m.get(t), define: (t, c) => m.set(t, c) };
const mod = await import(process.argv[2]);
const keys = {sensor:["pending_orders","waiting_mails","waiting_payments","error_orders","orders_overview","last_fetch","last_invoice"],switch:["test_mode","auto_fetch","auto_mail"],button:["fetch_events","fetch_shop","sync_payments","send_mails","mark_selected_mail","send_selected_mail","confirm_selected_payment","confirm_all_payments"],select:["waiting_mail","waiting_payment"]};
const entities = {}; for (const [d, ks] of Object.entries(keys)) for (const k of ks) entities[`${d}.x_${k}`] = {entity_id:`${d}.x_${k}`, platform:"wix_lexware", translation_key:k};
const hass = {entities, states:{}};
const Cls = m.get("ll-strategy-dashboard-wix-lexware");
const out = await Cls.generate({}, hass);
const text = JSON.stringify(out);
const empty = await Cls.generate({}, {entities: {}, states: {}});
console.log(JSON.stringify({
  views: out.views.map((v) => v.path), sections: out.views[0].sections.length,
  usesOverview: text.includes("sensor.x_orders_overview"), usesPayments: text.includes("button.x_confirm_all_payments") && text.includes("select.x_waiting_payment"),
  tags: [...m.keys()].sort(), emptyHint: JSON.stringify(empty).includes("nicht eingerichtet"),
}));
