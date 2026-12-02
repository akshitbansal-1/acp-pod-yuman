import { NavLink, Outlet } from "react-router";
import { useEggs } from "../eggs/EggsContext";
import { CAPTAIN } from "../eggs/eggs";
import ui from "./ui.module.css";

export function Layout() {
  const { captain } = useEggs();
  return (
    <div className={ui.layout}>
      <nav className={ui.nav}>
        <div className={ui.brand}>
          ops-copilot
          {captain && <span className={ui.captain}>{CAPTAIN}</span>}
        </div>
        <NavLink to="/" end>Overview</NavLink>
        <NavLink to="/changes">Changes</NavLink>
        <NavLink to="/incidents">Incidents</NavLink>
        <NavLink to="/services">Services</NavLink>
        <NavLink to="/system">System</NavLink>
      </nav>
      <main className={ui.main}>
        <Outlet />
      </main>
    </div>
  );
}
