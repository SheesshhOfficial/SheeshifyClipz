import { useCallback, useEffect, useState } from "react";
import { Clapperboard, FolderOpen, Settings as Gear, Sparkles, Cpu } from "lucide-react";
import { api, Meta, Project, SystemInfo } from "./api";
import { ToastProvider } from "./components/ui";
import Home from "./views/Home";
import ProjectView from "./views/Project";
import SettingsView from "./views/Settings";

type Route = { name: "home" } | { name: "project"; id: string } | { name: "settings" };

function parse(hash: string): Route {
  const m = hash.replace(/^#\/?/, "").split("/");
  if (m[0] === "project" && m[1]) return { name: "project", id: m[1] };
  if (m[0] === "settings") return { name: "settings" };
  return { name: "home" };
}

export default function App() {
  const [route, setRoute] = useState<Route>(parse(location.hash));
  const [projects, setProjects] = useState<Project[]>([]);
  const [meta, setMeta] = useState<Meta | null>(null);
  const [sys, setSys] = useState<SystemInfo | null>(null);
  const [offline, setOffline] = useState(false);

  useEffect(() => {
    const on = () => setRoute(parse(location.hash));
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);

  const refresh = useCallback(async () => {
    try {
      setProjects(await api.projects());
      setOffline(false);
    } catch {
      setOffline(true);
    }
  }, []);

  useEffect(() => {
    refresh();
    const iv = setInterval(refresh, 2000);
    return () => clearInterval(iv);
  }, [refresh]);

  useEffect(() => {
    api.meta().then(setMeta).catch(() => {});
    api.system().then(setSys).catch(() => {});
  }, []);

  const go = (h: string) => { location.hash = h; };
  const active = projects.filter((p) => ["queued", "downloading", "preparing", "transcribing", "ranking", "rendering", "packaging"].includes(p.status));

  return (
    <ToastProvider>
      <div className="titlebar" />
      <div className="app">
        <aside className="side">
          <div className="brand">
            <div className="brand-mark"><Sparkles size={18} /></div>
            <div className="brand-name">SheeshifyClipz<small>GTA 6 &amp; gaming clipper</small></div>
          </div>
          <button className={"nav-item" + (route.name === "home" ? " active" : "")} onClick={() => go("#/")}>
            <Clapperboard size={17} /> Projects
          </button>
          <button className={"nav-item" + (route.name === "settings" ? " active" : "")} onClick={() => go("#/settings")}>
            <Gear size={17} /> Settings
          </button>
          {projects.length > 0 && <div className="nav-sep">Recent</div>}
          {projects.slice(0, 7).map((p) => (
            <button key={p.id} className={"nav-item" + (route.name === "project" && route.id === p.id ? " active" : "")}
                    onClick={() => go(`#/project/${p.id}`)} title={p.title}>
              <FolderOpen size={16} />
              <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{p.title}</span>
            </button>
          ))}
          <div className="side-foot">
            <div className="row" style={{ gap: 8 }}>
              <Cpu size={15} />
              <span>{sys?.gpu?.gpu ? sys.gpu.gpu.replace("NVIDIA GeForce ", "") : "No GPU found"}</span>
            </div>
            <div className="small faint" style={{ marginTop: 4 }}>
              {offline ? "Backend offline" : active.length ? `${active.length} job${active.length > 1 ? "s" : ""} running` : "Idle"}
              {sys?.nvenc ? " · NVENC on" : ""}
            </div>
          </div>
        </aside>
        <main className="main">
          <div className="page">
            {offline && <div className="card" style={{ borderColor: "var(--bad)", marginBottom: 16 }}>Can't reach the local engine. It may still be starting up…</div>}
            {route.name === "home" && <Home projects={projects} refresh={refresh} meta={meta} open={(id) => go(`#/project/${id}`)} />}
            {route.name === "project" && <ProjectView key={route.id} id={route.id} meta={meta} back={() => go("#/")} refreshList={refresh} />}
            {route.name === "settings" && <SettingsView meta={meta} sys={sys} />}
          </div>
        </main>
      </div>
    </ToastProvider>
  );
}
