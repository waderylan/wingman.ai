import { webSources } from "../format.js";
import { Icon } from "../icons.jsx";

export function ResearchSources({ sources = [], timeZone }) {
  const safe = webSources(sources);
  if (!safe.length) return null;
  return <details className="research-sources" onToggle={(event) => {
    if (event.currentTarget.open) event.currentTarget.querySelector(".research-source-list")?.scrollIntoView({ block: "nearest" });
  }}>
    <summary aria-label="Web sources" title="Web sources"><Icon name="globe" /></summary>
    <div className="research-source-list">
      {safe.map((source, i) => <article key={i} className="research-source">
        <a href={source.url} target="_blank" rel="noopener noreferrer">{source.title || source.candidate || new URL(source.url).hostname}</a>
        {source.candidate && source.candidate !== source.title && <span className="small">{source.candidate}</span>}
        <div className="research-source-meta">
          <span>{new URL(source.url).hostname}</span>
          <span>{source.source_kind === "page" ? "Page excerpt" : source.source_kind === "search_snippet" ? "Search result" : "Source"}</span>
          {Number.isFinite(Date.parse(source.retrieved_at)) && <time dateTime={source.retrieved_at}>
            {new Date(source.retrieved_at).toLocaleString("en-US", { timeZone, dateStyle: "medium", timeStyle: "short" })}
          </time>}
        </div>
        {source.quote && <blockquote>{source.quote}</blockquote>}
        {source.price_quote && source.price_quote !== source.quote && <blockquote>{source.price_quote}</blockquote>}
      </article>)}
    </div>
  </details>;
}

export function SetupMessage({ turn, timeZone, children }) {
  return (
    <div className={`setup-message ${turn.role === "owner" ? "outgoing" : "incoming"}`}>
      {(turn.parts ?? [turn.text]).map((part, i) => <div key={i} className="message-bubble"><p>{part}</p></div>)}
      <ResearchSources sources={turn.sources} timeZone={timeZone} />
      {children}
    </div>
  );
}

export function WebSearchToggle({ on, onChange, disabled = false, hint }) {
  const label = hint ?? (on ? "Web search is on" : "Web search is off");
  return <button type="button" className="btn ghost icon-only search-toggle" aria-pressed={on} aria-label={label} title={label}
    disabled={disabled} onClick={() => onChange(!on)}><Icon name="globe" /></button>;
}
