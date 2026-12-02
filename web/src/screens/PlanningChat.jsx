import { groupTitle } from "../conversation.js";
import { Icon } from "../icons.jsx";
import { useApp } from "../context.js";
import { Link } from "../navigation.jsx";
import { SetupMessage } from "../components/research.jsx";
import { usePoll } from "../hooks.js";

export function PlanningChat({ groupId }) {
  const { me } = useApp();
  const group = usePoll(`/api/groups/${encodeURIComponent(groupId)}`, 0);
  const chat = usePoll(`/api/groups/${encodeURIComponent(groupId)}/planning-chat`, 0);
  const missing = [group.error, chat.error].some((e) => e?.status === 403 || e?.status === 404);
  if (missing) return <div className="empty">Not found</div>;
  if (!group.data || !chat.data) return group.error || chat.error ? <div className="empty">Could not load this chat</div> : null;
  return (
    <div className="planning-chat">
      <div className="page-head">
        <Link to={`/groups/${encodeURIComponent(groupId)}`} className="group-back"><Icon name="chevron-left" />Back</Link>
      </div>
      <h1>{groupTitle(group.data.group, me.id)}</h1>
      <div className="thread" role="log" aria-label="Planning conversation">
        {chat.data.entries.map((entry, i) => <SetupMessage key={i} turn={entry} timeZone={me.timezone} />)}
      </div>
    </div>
  );
}
