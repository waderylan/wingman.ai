import { createRoot } from "react-dom/client";
import { GroupList, GroupPage } from "./App.jsx";
import "./styles.css";

const match = window.location.pathname.match(/^\/groups\/([^/]+)/);
createRoot(document.getElementById("root")).render(
  match ? <GroupPage groupId={decodeURIComponent(match[1])} /> : <GroupList />,
);
