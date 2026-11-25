import { useState } from "react";
import { api } from "../api.js";
import { askedText, humanize, relativeTime, ruleText } from "../format.js";
import { Icon } from "../icons.jsx";
import { useApp } from "../main.jsx";
import { ConfirmCard, Switch, TypeIcon, usePoll } from "../ui.jsx";

const OPS = { number: ["<=", ">="], enum: ["==", "!="], string: ["==", "!="] };
const OP_WORDS = { "<=": "at most", ">=": "at least", "==": "is", "!=": "is not" };

function AddRule({ domain, revision, onDone }) {
  const fields = domain ? domain.proposal_fields.filter((f) => OPS[f.type]) : [];
  const [kind, setKind] = useState("hard");
  const [field, setField] = useState("");
  const [op, setOp] = useState("");
  const [value, setValue] = useState("");
  const [text, setText] = useState("");
  const [error, setError] = useState("");
  const f = fields.find((x) => x.name === field);
  const save = async (e) => {
    e.preventDefault();
    const rule = { kind, text: text.trim() || undefined, domain: domain?.id };
    if (f) Object.assign(rule, { field, op: op || OPS[f.type][0], value: f.type === "number" ? Number(value) : value });
    rule.text = rule.text ?? (f ? ruleText({ ...rule }, domain.proposal_fields) : "");
    try {
      const result = await api("/api/rules", { method: "POST", body: { rule, revision } });
      if (!result.change.saved && !result.change.pending) return setError(result.change.error);
      onDone();
    } catch (err) {
      setError(err.message);
    }
  };
  return (
    <form className="card card-pad stack" style={{ gap: 10 }} onSubmit={save}>
      <div className="segmented" role="group" aria-label="Kind" style={{ alignSelf: "flex-start" }}>
        <button type="button" aria-pressed={kind === "hard"} onClick={() => setKind("hard")}>Must-have</button>
        <button type="button" aria-pressed={kind === "soft"} onClick={() => setKind("soft")}>Wish</button>
      </div>
      {fields.length > 0 && (
        <div className="grid2" style={{ gridTemplateColumns: "1fr 120px 1fr" }}>
          <select className="select" aria-label="Field" value={field} onChange={(e) => { setField(e.target.value); setValue(""); setOp(""); }}>
            <option value="">Any</option>
            {fields.map((x) => <option key={x.name} value={x.name}>{x.label}</option>)}
          </select>
          {f && <select className="select" aria-label="Condition" value={op || OPS[f.type][0]} onChange={(e) => setOp(e.target.value)}>
            {OPS[f.type].map((o) => <option key={o} value={o}>{OP_WORDS[o]}</option>)}
          </select>}
          {f && (f.type === "enum"
            ? <select className="select" aria-label="Value" value={value} onChange={(e) => setValue(e.target.value)}>
              <option value="" />{f.values.map((v) => <option key={v} value={v}>{humanize(v)}</option>)}</select>
            : <input className="input" aria-label="Value" inputMode={f.type === "number" ? "decimal" : "text"} value={value} onChange={(e) => setValue(e.target.value)} />)}
        </div>
      )}
      <input className="input" aria-label="Rule" placeholder={f ? "Your words" : "Rule"} value={text} onChange={(e) => setText(e.target.value)} />
      {error && <div className="small text-bad">{error}</div>}
      <div className="row" style={{ justifyContent: "flex-end" }}>
        <button type="button" className="btn" onClick={onDone}>Cancel</button>
        <button className="btn primary" disabled={f ? value === "" : !text.trim()}>Save</button>
      </div>
    </form>
  );
}

function Sharing({ sharing, domains, onDone }) {
  const limits = [...new Map(domains.flatMap((d) => d.proposal_fields).filter((f) => f.type === "number" || f.type === "enum")
    .map((f) => [f.name, f])).values()];
  const set = async (change) => {
    await api("/api/sharing", { method: "PUT", body: { ...sharing, ...change } });
    onDone();
  };
  return (
    <section className="section">
      <h3>Sharing with new groups</h3>
      <div className="list">
        <div className="item"><span className="grow">Reasons</span><Switch label="Reasons" checked={sharing.reasons} onChange={(v) => set({ reasons: v })} /></div>
        <div className="item"><span className="grow">Busy times</span><Switch label="Busy times" checked={sharing.availability} onChange={(v) => set({ availability: v })} /></div>
        {limits.map((f) => (
          <div key={f.name} className="item">
            <span className="grow">Limit on {f.label.toLowerCase()}</span>
            <Switch label={`Limit on ${f.label}`} checked={sharing.limits.includes(f.name)}
              onChange={(v) => set({ limits: v ? [...sharing.limits, f.name] : sharing.limits.filter((x) => x !== f.name) })} />
          </div>
        ))}
      </div>
    </section>
  );
}

export function RulesPage() {
  const { home, reloadHome, domains } = useApp();
  const { data, reload } = usePoll("/api/rules", 0);
  const refused = usePoll("/api/refused", 0);
  const [adding, setAdding] = useState(null);
  if (!data || !domains) return null;
  const refresh = () => { reload(); reloadHome(); };
  const remove = async (rule) => {
    await api(`/api/rules/${rule.id}?revision=${data.revision}`, { method: "DELETE" });
    refresh();
  };
  const groups = [...domains.map((d) => ({ key: d.id, domain: d, title: d.title })), { key: "all", domain: null, title: "Every type" }];
  return (
    <div className="stack" style={{ gap: 28 }}>
      <div className="page-head" style={{ marginBottom: 0 }}><h1 className="screen-title">Rules</h1></div>
      {home?.confirmations?.map((c) => <ConfirmCard key={c.thread_id} item={c} domains={domains} onDone={refresh} />)}
      {groups.map(({ key, domain, title }) => {
        const rules = data.preferences.filter((p) => (p.domain ?? null) === (domain?.id ?? null));
        return (
          <section key={key} className="section">
            <div className="row">
              {domain ? <TypeIcon icon={domain.icon} /> : null}
              <h2 className="grow">{title}</h2>
              <button className="btn ghost icon-only" aria-label={`Add rule to ${title}`} onClick={() => setAdding(key)}><Icon name="plus" /></button>
            </div>
            {adding === key && <AddRule domain={domain} revision={data.revision} onDone={() => { setAdding(null); refresh(); }} />}
            {rules.length > 0 ? (
              <div className="list">
                {rules.map((rule) => (
                  <div key={rule.id} className="item rule">
                    <span className={`kind ${rule.kind}`}>{rule.kind === "hard" ? "Must-have" : "Wish"}</span>
                    <div className="grow">
                      <div>{ruleText(rule, domain?.proposal_fields)}</div>
                      {rule.source === "inferred" && <div className="small faint">Inferred</div>}
                    </div>
                    <button className="btn ghost icon-only" aria-label="Remove rule" onClick={() => remove(rule)}><Icon name="x" /></button>
                  </div>
                ))}
              </div>
            ) : adding !== key && <div className="empty small">No rules</div>}
          </section>
        );
      })}
      <Sharing sharing={data.sharing} domains={domains} onDone={reload} />
      {refused.data?.refused.length > 0 && (
        <section className="section">
          <h3>Blocked requests</h3>
          <div className="list">
            {refused.data.refused.slice(0, 8).map((r, i) => (
              <div key={i} className="item">
                <span className="grow">{askedText(r.asked, domains.flatMap((d) => d.proposal_fields))}</span>
                <span className="small muted">{relativeTime(r.at * 1000)}</span>
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
