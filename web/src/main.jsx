import { createRoot } from "react-dom/client";
import { GroupList, GroupPage, SignIn } from "./App.jsx";
import "./styles.css";

const match = window.location.pathname.match(/^\/groups\/([^/]+)/);
createRoot(document.getElementById("root")).render(
  window.location.pathname === "/login" ? <SignIn /> : match ? <GroupPage groupId={decodeURIComponent(match[1])} /> : <GroupList />,
);
